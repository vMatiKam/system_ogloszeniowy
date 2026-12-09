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

// --- SŁOWNIK SEMANTYCZNY (FALLBACK LOKALNY W GO) ---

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
	{"darmowe", "za darmo", "bezplatnie", "oddam", "gratis"},
	{"ksiazka", "ksiazki", "lektura", "czytanie", "powiesc", "podrecznik", "literatura", "komiks", "wiedzmin"},
	{"muzyka", "koncert", "festiwal", "gitara", "pianino", "instrument", "sluchawki", "audio"},
	{"bilet", "bilety", "wejsciowka", "karnet", "voucher", "wydarzenie", "teatr", "kino", "mecz"},
}

var polishStopWords = map[string]bool{
	"dla": true, "do": true, "na": true, "od": true, "po": true,
	"za": true, "ze": true, "we": true, "lub": true, "czy": true,
	"jak": true, "tak": true, "nie": true, "jest": true, "oraz": true,
	"przez": true, "przy": true, "bez": true, "pod": true, "nad": true,
	"ten": true, "ta": true, "to": true, "tym": true, "tej": true,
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
		if len(t) >= 2 && !polishStopWords[t] {
			tokens = append(tokens, t)
		}
	}
	return tokens
}

func stemMatch(docWord, queryTerm string) bool {
	if docWord == queryTerm {
		return true
	}
	if len(queryTerm) <= 4 {
		if strings.HasPrefix(docWord, queryTerm) && len(docWord)-len(queryTerm) <= 2 {
			suffix := docWord[len(queryTerm):]
			if queryTerm == "kolo" && strings.HasPrefix(suffix, "r") {
				return false
			}
			return true
		}
		return false
	}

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

// --- WYWOŁANIA ZEWNĘTRZNYCH MODELI AI (GEMINI + OPENROUTER) ---

func cleanJSONMarkdown(raw string) string {
	s := strings.TrimSpace(raw)
	s = strings.TrimPrefix(s, "```json")
	s = strings.TrimPrefix(s, "```")
	s = strings.TrimSuffix(s, "```")
	return strings.TrimSpace(s)
}

func askGemini(prompt string, timeout time.Duration) (string, bool) {
	apiKey := os.Getenv("GEMINI_API_KEY")
	if apiKey == "" {
		return "", false
	}

	geminiModels := []string{
		"gemini-3.5-flash-lite",
		"gemini-2.5-flash",
	}

	payload := map[string]interface{}{
		"contents": []map[string]interface{}{
			{"parts": []map[string]string{{"text": prompt}}},
		},
		"generationConfig": map[string]interface{}{
			"temperature":      0.1,
			"responseMimeType": "application/json",
		},
	}
	bodyBytes, _ := json.Marshal(payload)

	perModelTimeout := timeout / time.Duration(len(geminiModels))
	if perModelTimeout < 5*time.Second {
		perModelTimeout = 5 * time.Second
	}
	client := &http.Client{Timeout: perModelTimeout}

	for _, model := range geminiModels {
		endpoint := "https://" + "[generativelanguage.googleapis.com/v1beta/models/](https://generativelanguage.googleapis.com/v1beta/models/)" + model + ":generateContent?key=" + apiKey
		resp, err := client.Post(endpoint, "application/json", bytes.NewBuffer(bodyBytes))
		if err != nil {
			log.Printf("Gemini (%s) HTTP error: %v", model, err)
			continue
		}

		rawResp, _ := io.ReadAll(resp.Body)
		resp.Body.Close()

		if resp.StatusCode != 200 {
			log.Printf("Gemini (%s) non-200 status=%d body=%s", model, resp.StatusCode, string(rawResp))
			continue
		}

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
			log.Printf("Gemini (%s) JSON parse error: %v", model, err)
			continue
		}

		text := cleanJSONMarkdown(geminiOut.Candidates[0].Content.Parts[0].Text)
		if text != "" {
			return text, true
		}
	}

	return "", false
}

func getFreeOpenRouterModels() []string {
	client := &http.Client{Timeout: 3 * time.Second}
	resp, err := client.Get("https://" + "openrouter.ai/api/v1/models")
	if err != nil {
		return []string{"openrouter/free"}
	}
	defer resp.Body.Close()

	var modelsResp struct {
		Data []struct {
			ID      string `json:"id"`
			Pricing struct {
				Prompt     string `json:"prompt"`
				Completion string `json:"completion"`
			} `json:"pricing"`
		} `json:"data"`
	}
	if err := json.NewDecoder(resp.Body).Decode(&modelsResp); err != nil {
		return []string{"openrouter/free"}
	}

	trustedPrefixes := []string{"google/", "meta-llama/", "mistralai/", "qwen/", "deepseek/", "nvidia/"}
	var free []string
	for _, m := range modelsResp.Data {
		if m.Pricing.Prompt == "0" && m.Pricing.Completion == "0" && strings.HasSuffix(m.ID, ":free") {
			for _, prefix := range trustedPrefixes {
				if strings.HasPrefix(m.ID, prefix) {
					free = append(free, m.ID)
					break
				}
			}
			if len(free) >= 3 {
				break
			}
		}
	}
	if len(free) == 0 {
		return []string{"openrouter/free"}
	}
	return free
}

func askOpenAI(prompt string, timeout time.Duration) (string, bool) {
	apiKey := os.Getenv("OPENAI_API_KEY")
	if apiKey == "" {
		return "", false
	}

	freeModels := getFreeOpenRouterModels()

	endpoint := "https://" + "openrouter.ai/api/v1/chat/completions"
	perModelTimeout := timeout / time.Duration(len(freeModels))
	if perModelTimeout < 4*time.Second {
		perModelTimeout = 4 * time.Second
	}
	client := &http.Client{Timeout: perModelTimeout}

	for _, model := range freeModels {
		payload := map[string]interface{}{
			"model":       model,
			"temperature": 0.1,
			"messages": []map[string]string{
				{"role": "system", "content": "Odpowiadasz wyłącznie poprawnym obiektem JSON zgodnym ze schematem z polecenia. Nie dodawaj żadnego tekstu poza JSON."},
				{"role": "user", "content": prompt},
			},
		}
		bodyBytes, _ := json.Marshal(payload)

		req, err := http.NewRequest(http.MethodPost, endpoint, bytes.NewBuffer(bodyBytes))
		if err != nil {
			continue
		}
		req.Header.Set("Content-Type", "application/json")
		req.Header.Set("Authorization", "Bearer "+apiKey)
		req.Header.Set("HTTP-Referer", "[https://system-ogloszeniowy.onrender.com](https://system-ogloszeniowy.onrender.com)")
		req.Header.Set("X-Title", "System Ogloszeniowy AI")

		resp, err := client.Do(req)
		if err != nil {
			log.Printf("OpenRouter (%s) HTTP error: %v", model, err)
			continue
		}

		rawResp, _ := io.ReadAll(resp.Body)
		resp.Body.Close()

		if resp.StatusCode != 200 {
			log.Printf("OpenRouter (%s) non-200 status=%d body=%s", model, resp.StatusCode, string(rawResp))
			continue
		}

		var openAIOut struct {
			Choices []struct {
				Message struct {
					Content string `json:"content"`
				} `json:"message"`
			} `json:"choices"`
		}
		if err := json.Unmarshal(rawResp, &openAIOut); err != nil || len(openAIOut.Choices) == 0 {
			log.Printf("OpenRouter (%s) JSON parse error: %v | raw=%s", model, err, string(rawResp))
			continue
		}

		content := cleanJSONMarkdown(openAIOut.Choices[0].Message.Content)
		if content != "" {
			return content, true
		}
	}

	return "", false
}

// askAI próbuje najpierw Google Gemini (14s), a w razie błędu/przeciążenia przełącza się na OpenRouter (12s)
func askAI(prompt string) (string, string, bool) {
	if res, ok := askGemini(prompt, 14*time.Second); ok {
		return res, "gemini", true
	}
	if res, ok := askOpenAI(prompt, 12*time.Second); ok {
		return res, "openrouter", true
	}
	return "", "fallback-go", false
}

// --- MODERACJA AI ---

func callExternalAIModeration(text, imageURL, context string) (bool, int, string, bool) {
	if strings.TrimSpace(text) == "" {
		return true, 0, "", false
	}

	prompt := fmt.Sprintf(
		"Jesteś moderatorem polskiego portalu ogłoszeniowego (kontekst: %s). "+
			"Oceń treść pod kątem spamu, oszustw (phishing, kod BLIK, fałszywa wysyłka, wyłudzenia danych karty), wulgaryzmów, mowy nienawiści oraz treści nielegalnych. "+
			"Tekst: %q. URL obrazu: %q. "+
			"Zwróć JSON: {\"is_approved\": true/false, \"risk_score\": 0-100, \"reason\": \"krótkie uzasadnienie po polsku\"}",
		context, text, imageURL,
	)

	rawJSON, provider, ok := askAI(prompt)
	if !ok {
		return true, 0, "", false
	}

	var parsed ModerateResponse
	if err := json.Unmarshal([]byte(rawJSON), &parsed); err != nil {
		return true, 0, "", false
	}
	log.Printf("Moderacja wykonana przez: %s (approved=%v, risk=%d)", provider, parsed.IsApproved, parsed.RiskScore)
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

	// 1. Jeśli skonfigurowano Gemini lub OpenRouter, użyj zewnętrznego modelu AI
	if approved, score, reason, ok := callExternalAIModeration(req.Text, req.ImageURL, req.Context); ok {
		w.Header().Set("Content-Type", "application/json")
		json.NewEncoder(w).Encode(ModerateResponse{
			IsApproved: approved,
			RiskScore:  score,
			Reason:     reason,
		})
		return
	}

	// 2. Fallback: równoległa analiza w Goroutines w Go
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
	finalReason := "Treść zweryfikowana pozytywnie."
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

func callExternalAISearch(query string, listings []ListingItem) ([]SearchResult, bool) {
	if (os.Getenv("GEMINI_API_KEY") == "" && os.Getenv("OPENAI_API_KEY") == "") || len(listings) == 0 {
		return nil, false
	}

	var catalog strings.Builder
	for _, item := range listings {
		catalog.WriteString(fmt.Sprintf("- ID:%d | Kategoria:%s | Tytuł:%s | Opis:%s\n", item.ID, item.Category, item.Title, item.Description))
	}

	prompt := fmt.Sprintf(
		"Jesteś precyzyjną wyszukiwarką semantyczną polskiego portalu ogłoszeniowego. "+
			"Użytkownik wpisał zapytanie: %q.\n"+
			"Zasady wyboru ogłoszeń:\n"+
			"1. Wybierz WYŁĄCZNIE te ogłoszenia, które bezpośrednio i sensownie odpowiadają intencji całego zapytania (uwzględnij polską fleksję i synonimy).\n"+
			"2. NIE dopasowuj ogłoszeń na siłę po pojedynczym ogólnym słowie (np. jeśli ktoś szuka 'prezent dla fana fantasy', NIE zwracaj darmowych kabli, talerzy czy monitora tylko dlatego, że są za darmo).\n"+
			"3. Przypisz ocenę trafności 'score' od 0.0 do 1.0 i zwróć TYLKO ogłoszenia z score >= 0.65, posortowane malejąco według score.\n\n"+
			"Lista ogłoszeń:\n%s\n"+
			"Zwróć wyłącznie czysty JSON: {\"results\": [{\"id\": 123, \"score\": 0.95}]} lub {\"results\": []} jeśli nic dobrze nie pasuje.",
		query, catalog.String(),
	)

	rawJSON, provider, ok := askAI(prompt)
	if !ok {
		return nil, false
	}

	var parsed SearchResponse
	if err := json.Unmarshal([]byte(rawJSON), &parsed); err != nil {
		return nil, false
	}

	filtered := make([]SearchResult, 0)
	for _, r := range parsed.Results {
		if r.Score >= 0.65 {
			filtered = append(filtered, r)
		}
	}
	log.Printf("Wyszukiwanie %q obsłużone przez: %s (wyników: %d)", query, provider, len(filtered))
	return filtered, true
}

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

	// 1. Najpierw spróbuj wyszukiwania semantycznego przez Gemini / OpenRouter
	if aiResults, ok := callExternalAISearch(req.Query, req.Listings); ok {
		w.Header().Set("Content-Type", "application/json")
		json.NewEncoder(w).Encode(SearchResponse{Results: aiResults})
		return
	}

	// 2. Fallback: lokalny silnik tokenizacji i słownika synonimów w Go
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
	hasGemini := os.Getenv("GEMINI_API_KEY") != ""
	hasOpenAI := os.Getenv("OPENAI_API_KEY") != ""
	w.Header().Set("Content-Type", "application/json")
	w.Write([]byte(fmt.Sprintf(
		`{"status":"ok","service":"go-ai-microservice","gemini_enabled":%v,"openai_enabled":%v}`,
		hasGemini, hasOpenAI,
	)))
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