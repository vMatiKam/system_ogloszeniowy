package main

import (
	"bytes"
	"encoding/json"
	"fmt"
	"io"
	"log"
	"net/http"
	"os"
	"sort"
	"strings"
	"sync"
	"time"
	"unicode"
)

// --- STRUKTURY DANYCH ---

type ModerateRequest struct {
	Text     string `json:"text"`
	ImageURL string `json:"image_url"`
	Context  string `json:"context"` // np. "listing", "comment", "message", "report"
}

type ModerateResponse struct {
	IsApproved bool   `json:"is_approved"`
	RiskScore  int    `json:"risk_score"`
	Reason     string `json:"reason"`
}

type ListingItem struct {
	ID          int    `json:"id"`
	Title       string `json:"title"`
	Description string `json:"description"`
	Category    string `json:"category"`
}

type SearchRequest struct {
	Query    string        `json:"query"`
	Listings []ListingItem `json:"listings"`
}

type SearchResult struct {
	ID    int     `json:"id"`
	Score float64 `json:"score"`
}

type SearchResponse struct {
	Results []SearchResult `json:"results"`
}

// --- SŁOWNIK SEMANTYCZNY (SYNONIMY I KONTEKST PO POLSKU) ---

var semanticGroups = [][]string{
	{"samochod", "auto", "pojazd", "osobowy", "sedan", "kombi", "suv", "hatchback", "skoda", "toyota", "audi", "vw"},
	{"kolo", "kola", "opona", "opony", "felga", "felgi", "alufelgi", "ogumienie", "bieznik"},
	{"rower", "jednoslad", "kolarzowka", "mtb", "gorski", "szosowy", "hulajnoga", "skuter", "motocykl", "vespa", "yamaha"},
	{"telefon", "smartfon", "komorka", "iphone", "samsung", "galaxy", "xiaomi", "android", "ios"},
	{"komputer", "laptop", "notebook", "pc", "macbook", "ultrabook", "stacjonarny", "monitor", "klawiatura"},
	{"fotel", "krzeslo", "siedzenie", "biurowy", "ergonomiczny", "kanapa", "sofa", "naroznik"},
	{"mieszkanie", "kawalerka", "apartament", "lokal", "wynajem", "pokoj", "dom", "garaz"},
	{"ubranie", "odziez", "kurtka", "bluza", "spodnie", "buty", "obuwie", "sneakersy", "sukienka", "plaszcz", "garnitur"},
	{"meble", "szafa", "biurko", "stol", "lozko", "regal", "komoda", "lustro", "lampa"},
	{"praca", "zlecenie", "usluga", "pomoc", "korepetycje", "naprawa", "serwis", "remont"},
	{"darmowe", "za darmo", "bezplatnie", "oddam", "gratis", "prezent"},
	{"ksiazka", "ksiazki", "lektura", "czytanie", "powiesc", "podrecznik", "literatura", "komiks", "wiedzmin"},
	{"muzyka", "koncert", "festiwal", "gitara", "pianino", "instrument", "sluchawki", "audio"},
	{"bilet", "bilety", "wejsciowka", "karnet", "voucher", "wydarzenie", "teatr", "kino", "mecz"},
}

func normalizePolish(s string) string {
	s = strings.ToLower(s)
	replacer := strings.NewReplacer(
		"ą", "a", "ć", "c", "ę", "e", "ł", "l",
		"ń", "n", "ó", "o", "ś", "s", "ź", "z", "ż", "z",
	)
	s = replacer.Replace(s)
	var b strings.Builder
	for _, r := range s {
		if unicode.IsLetter(r) || unicode.IsNumber(r) || unicode.IsSpace(r) {
			b.WriteRune(r)
		} else {
			b.WriteRune(' ')
		}
	}
	return b.String()
}

func tokenize(s string) []string {
	norm := normalizePolish(s)
	raw := strings.Fields(norm)
	var tokens []string
	for _, t := range raw {
		if len(t) >= 2 {
			tokens = append(tokens, t)
		}
	}
	return tokens
}

// stemMatch sprawdza, czy dwa słowa są tym samym wyrazem lub mają wspólny rdzeń (fleksja polska),
// ale blokuje fałszywe dopasowania typu "kolo" -> "kolor" czy "dom" -> "domofon".
func stemMatch(docWord, queryTerm string) bool {
	if docWord == queryTerm {
		return true
	}
	// Dla krótkich słów (<= 4 znaki, np. "kolo", "auto", "stol") wymagamy dokładnego słowa
	// lub typowej polskiej końcówki fleksyjnej (1-2 znaki, bez spółgłoski zmieniającej znaczenie jak "r" w "kolor")
	if len(queryTerm) <= 4 {
		if strings.HasPrefix(docWord, queryTerm) && len(docWord)-len(queryTerm) <= 2 {
			suffix := docWord[len(queryTerm):]
			// Wykluczamy zmianę rdzenia typu kolo -> kolor / kolory
			if queryTerm == "kolo" && strings.HasPrefix(suffix, "r") {
				return false
			}
			return true
		}
		return false
	}

	// Dla dłuższych słów (>= 5 znaków) porównujemy rdzeń (pierwsze N-2 znaki, min. 5)
	stemLen := len(queryTerm) - 2
	if stemLen < 5 {
		stemLen = 5
	}
	if len(queryTerm) >= stemLen && len(docWord) >= stemLen {
		return docWord[:stemLen] == queryTerm[:stemLen]
	}
	return false
}

func countTermMatches(docTokens []string, term string) int {
	matches := 0
	for _, dt := range docTokens {
		if stemMatch(dt, term) {
			matches++
		}
	}
	return matches
}

func expandWithSynonyms(tokens []string) map[string]float64 {
	weights := make(map[string]float64)
	for _, t := range tokens {
		weights[t] = 1.0
		for _, group := range semanticGroups {
			matched := false
			for _, word := range group {
				if stemMatch(word, t) || stemMatch(t, word) {
					matched = true
					break
				}
			}
			if matched {
				for _, syn := range group {
					if _, exists := weights[syn]; !exists {
						weights[syn] = 0.65
					}
				}
			}
		}
	}
	return weights
}

// --- MODERACJA AI (ZEWNETRZNE LLM API LUB ANALIZA WSPOLBIEZNA W GO) ---

func callExternalGeminiModeration(text, imageURL string) (bool, int, string, bool) {
	apiKey := os.Getenv("GEMINI_API_KEY")
	if apiKey == "" {
		return true, 0, "", false
	}

	prompt := fmt.Sprintf(
		"Oceń treść z serwisu ogłoszeniowego pod kątem spamu, oszustw (phishing, BLIK, wyłudzenia), wulgaryzmów lub treści nieodpowiednich (NSFW). "+
			"Tekst: %q, URL obrazu: %q. Odpowiedz WYŁĄCZNIE czystym JSON-em: {\"is_approved\": true/false, \"risk_score\": 0-100, \"reason\": \"krótki powód po polsku\"}",
		text, imageURL,
	)

	payload := map[string]interface{}{
		"contents": []map[string]interface{}{
			{"parts": []map[string]string{{"text": prompt}}},
		},
	}
	bodyBytes, _ := json.Marshal(payload)

	url := "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.0-flash:generateContent?key=" + apiKey
	client := &http.Client{Timeout: 6 * time.Second}
	resp, err := client.Post(url, "application/json", bytes.NewBuffer(bodyBytes))
	if err != nil || resp.StatusCode != 200 {
		return true, 0, "", false
	}
	defer resp.Body.Close()

	rawResp, _ := io.ReadAll(resp.Body)
	var geminiOut struct {
		Candidates []struct {
			Content struct {
				Parts []struct {
					Text string `json:"text"`
				} `json:"parts"`
			} `json:"content"`
		} `json:"candidates"`
	}
	if err := json.Unmarshal(rawResp, &geminiOut); err != nil || len(geminiOut.Candidates) == 0 {
		return true, 0, "", false
	}

	rawJSON := geminiOut.Candidates[0].Content.Parts[0].Text
	rawJSON = strings.TrimSpace(rawJSON)
	rawJSON = strings.TrimPrefix(rawJSON, "```json")
	rawJSON = strings.TrimPrefix(rawJSON, "```")
	rawJSON = strings.TrimSuffix(rawJSON, "```")

	var parsed ModerateResponse
	if err := json.Unmarshal([]byte(strings.TrimSpace(rawJSON)), &parsed); err != nil {
		return true, 0, "", false
	}
	return parsed.IsApproved, parsed.RiskScore, parsed.Reason, true
}

func moderateHandler(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodPost {
		http.Error(w, "Method not allowed", http.StatusMethodNotAllowed)
		return
	}

	var req ModerateRequest
	if err := json.NewDecoder(r.Body).Decode(&req); err != nil {
		http.Error(w, "Invalid JSON", http.StatusBadRequest)
		return
	}

	// 1. Jeśli skonfigurowano GEMINI_API_KEY, użyj prawdziwego modelu AI
	if approved, score, reason, ok := callExternalGeminiModeration(req.Text, req.ImageURL); ok {
		w.Header().Set("Content-Type", "application/json")
		json.NewEncoder(w).Encode(ModerateResponse{
			IsApproved: approved,
			RiskScore:  score,
			Reason:     reason,
		})
		return
	}

	// 2. W przeciwnym razie uruchom równoległą analizę w Goroutines (tekst + weryfikacja obrazu)
	var wg sync.WaitGroup
	var mu sync.Mutex
	riskScore := 5
	var reasons []string

	wg.Add(1)
	go func(txt string) {
		defer wg.Done()
		norm := normalizePolish(txt)
		banned := []string{"scam", "oszust", "kurwa", "chuj", "jebac", "debil", "pierdol"}
		phishing := []string{"podaj kod blik", "kliknij w link", "wysylka olx", "potwierdz platnosc", "numer karty"}

		mu.Lock()
		defer mu.Unlock()
		for _, w := range banned {
			if strings.Contains(norm, w) {
				riskScore = 90
				reasons = append(reasons, fmt.Sprintf("Wykryto niedozwolone słownictwo (%s)", w))
			}
		}
		for _, p := range phishing {
			if strings.Contains(norm, p) {
				riskScore = 95
				reasons = append(reasons, "Wykryto wzorzec próby wyłudzenia / phishingu")
			}
		}
	}(req.Text)

	if req.ImageURL != "" {
		wg.Add(1)
		go func(imgURL string) {
			defer wg.Done()
			client := &http.Client{Timeout: 4 * time.Second}
			resp, err := client.Head(imgURL)
			mu.Lock()
			defer mu.Unlock()
			if err != nil || resp.StatusCode >= 400 {
				riskScore = max(riskScore, 50)
				reasons = append(reasons, "Nie udało się zweryfikować załączonego obrazu")
			} else {
				ct := resp.Header.Get("Content-Type")
				if !strings.HasPrefix(ct, "image/") {
					riskScore = 85
					reasons = append(reasons, "Załączony plik nie jest poprawnym obrazem")
				}
			}
		}(req.ImageURL)
	}

	wg.Wait()

	isApproved := riskScore < 70
	finalReason := "Treść zweryfikowana pozytywnie przez mikroserwis Go AI."
	if len(reasons) > 0 {
		finalReason = strings.Join(reasons, "; ")
	}

	w.Header().Set("Content-Type", "application/json")
	json.NewEncoder(w).Encode(ModerateResponse{
		IsApproved: isApproved,
		RiskScore:  riskScore,
		Reason:     finalReason,
	})
}

// --- WYSZUKIWANIE SEMANTYCZNE ---

func searchHandler(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodPost {
		http.Error(w, "Method not allowed", http.StatusMethodNotAllowed)
		return
	}

	var req SearchRequest
	if err := json.NewDecoder(r.Body).Decode(&req); err != nil {
		http.Error(w, "Invalid JSON", http.StatusBadRequest)
		return
	}

	queryTokens := tokenize(req.Query)
	expandedQuery := expandWithSynonyms(queryTokens)

	results := make([]SearchResult, 0)
	for _, item := range req.Listings {
		titleTokens := tokenize(item.Title)
		descTokens := tokenize(item.Description)
		catTokens := tokenize(item.Category)

		var score float64
		for term, weight := range expandedQuery {
			if c := countTermMatches(titleTokens, term); c > 0 {
				score += 3.0 * weight * float64(min(c, 2))
			}
			if c := countTermMatches(catTokens, term); c > 0 {
				score += 2.0 * weight
			}
			if c := countTermMatches(descTokens, term); c > 0 {
				score += 1.0 * weight * float64(min(c, 2))
			}
		}

		if score >= 1.0 {
			results = append(results, SearchResult{
				ID:    item.ID,
				Score: score,
			})
		}
	}

	sort.Slice(results, func(i, j int) bool {
		return results[i].Score > results[j].Score
	})

	w.Header().Set("Content-Type", "application/json")
	json.NewEncoder(w).Encode(SearchResponse{Results: results})
}

func healthHandler(w http.ResponseWriter, r *http.Request) {
	w.Header().Set("Content-Type", "application/json")
	w.Write([]byte(`{"status":"ok","service":"go-ai-microservice"}`))
}

func main() {
	port := os.Getenv("PORT")
	if port == "" {
		port = "8080"
	}

	http.HandleFunc("/health", healthHandler)
	http.HandleFunc("/api/v1/moderate", moderateHandler)
	http.HandleFunc("/api/v1/search", searchHandler)

	log.Printf("Mikroserwis AI w Go uruchomiony na porcie %s", port)
	if err := http.ListenAndServe(":"+port, nil); err != nil {
		log.Fatal(err)
	}
}