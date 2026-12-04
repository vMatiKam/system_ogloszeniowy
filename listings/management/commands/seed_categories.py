from django.core.management.base import BaseCommand
from django.utils.text import slugify
from listings.models import Category

CATEGORIES_TREE = [
    {
        "name": "Wydarzenia i Spotkania",
        "order": 0,
        "custom_fields": ["Data wydarzenia", "Godzina", "Miejsce / Obiekt", "Organizator"],
        "children": [
            {"name": "Koncerty i festiwale", "custom_fields": ["Data wydarzenia", "Artysta / Zespół", "Miejsce", "Rodzaj biletu"]},
            {"name": "Bilety i wejściówki", "custom_fields": ["Data wydarzenia", "Liczba biletów", "Sektor / Rząd"]},
            {"name": "Warsztaty i konferencje", "custom_fields": ["Data wydarzenia", "Tematyka", "Tryb (stacjonarnie/online)"]},
            {"name": "Wydarzenia sportowe", "custom_fields": ["Data wydarzenia", "Dyscyplina", "Poziom zaawansowania"]},
            {"name": "Spotkania lokalne i hobby", "custom_fields": ["Data wydarzenia", "Godzina", "Miejsce spotkania"]},
            {"name": "Teatr, kino i wystawy", "custom_fields": ["Data wydarzenia", "Tytuł", "Miejsce"]},
        ],
    },
    {
        "name": "Elektronika",
        "order": 1,
        "custom_fields": ["Marka", "Model", "Gwarancja"],
        "children": [
            {"name": "Smartfony i telefony", "custom_fields": ["Marka", "Model", "Pamięć wbudowana", "Kolor"]},
            {"name": "Komputery i laptopy", "custom_fields": ["Procesor", "Pamięć RAM", "Dysk", "Karta graficzna"]},
            {"name": "TV, Audio i RTV", "custom_fields": ["Marka", "Przekątna ekranu", "Rozdzielczość"]},
            {"name": "Konsole i gry", "custom_fields": ["Platforma", "Wersja pudełkowa/cyfrowa"]},
            {"name": "Fotografia i kamery", "custom_fields": ["Marka", "Typ matrycy", "Obiektyw w zestawie"]},
            {"name": "Akcesoria i części", "custom_fields": ["Kompatybilność", "Złącze"]},
        ],
    },
    {
        "name": "Motoryzacja",
        "order": 2,
        "custom_fields": ["Rok produkcji", "Przebieg (km)", "Paliwo"],
        "children": [
            {"name": "Samochody osobowe", "custom_fields": ["Marka", "Model", "Rok produkcji", "Przebieg (km)", "Rodzaj paliwa", "Moc silnika (KM)"]},
            {"name": "Motocykle i skutery", "custom_fields": ["Marka", "Rok produkcji", "Pojemność (cm³)", "Przebieg (km)"]},
            {"name": "Części samochodowe", "custom_fields": ["Marka pojazdu", "Numer katalogowy", "Strona zabudowy"]},
            {"name": "Opony i felgi", "custom_fields": ["Rozmiar", "Sezon", "Rok produkcji (DOT)"]},
        ],
    },
    {
        "name": "Nieruchomości",
        "order": 3,
        "custom_fields": ["Powierzchnia (m²)", "Piętro"],
        "children": [
            {"name": "Mieszkania na sprzedaż", "custom_fields": ["Powierzchnia (m²)", "Liczba pokoi", "Piętro", "Rynek"]},
            {"name": "Mieszkania na wynajem", "custom_fields": ["Powierzchnia (m²)", "Liczba pokoi", "Czynsz dodatkowy (zł)", "Kaucja (zł)"]},
            {"name": "Domy", "custom_fields": ["Powierzchnia domu (m²)", "Powierzchnia działki (m²)", "Liczba pokoi"]},
            {"name": "Pokoje i stancje", "custom_fields": ["Typ pokoju", "Dostępne od"]},
            {"name": "Garaże i miejsca postojowe", "custom_fields": ["Typ", "Powierzchnia (m²)"]},
        ],
    },
    {
        "name": "Dom i Ogród",
        "order": 4,
        "custom_fields": ["Wymiary", "Materiał"],
        "children": [
            {"name": "Meble", "custom_fields": ["Wymiary (szer. x wys. x gł.)", "Kolor", "Materiał"]},
            {"name": "Ogród i narzędzia", "custom_fields": ["Zasilanie", "Moc"]},
            {"name": "Wyposażenie wnętrz", "custom_fields": ["Kolor", "Styl"]},
            {"name": "Materiały budowlane", "custom_fields": ["Ilość / Metraż", "Producent"]},
        ],
    },
    {
        "name": "Moda i Odzież",
        "order": 5,
        "custom_fields": ["Rozmiar", "Marka", "Kolor"],
        "children": [
            {"name": "Odzież damska", "custom_fields": ["Rozmiar", "Marka", "Kolor", "Materiał"]},
            {"name": "Odzież męska", "custom_fields": ["Rozmiar", "Marka", "Kolor", "Materiał"]},
            {"name": "Obuwie", "custom_fields": ["Rozmiar (EU)", "Długość wkładki (cm)", "Marka"]},
            {"name": "Zegarki i biżuteria", "custom_fields": ["Marka", "Materiał", "Mechanizm"]},
        ],
    },
    {
        "name": "Sport i Hobby",
        "order": 6,
        "custom_fields": ["Marka", "Przeznaczenie"],
        "children": [
            {"name": "Rowery i hulajnogi", "custom_fields": ["Typ roweru", "Rozmiar ramy", "Rozmiar kół (cale)", "Marka"]},
            {"name": "Siłownia i fitness", "custom_fields": ["Waga / Obciążenie", "Marka"]},
            {"name": "Książki i komiksy", "custom_fields": ["Autor", "Wydawnictwo", "Okładka", "Rok wydania"]},
            {"name": "Instrumenty muzyczne", "custom_fields": ["Typ instrumentu", "Marka", "Model"]},
        ],
    },
    {
        "name": "Dla Dzieci",
        "order": 7,
        "custom_fields": ["Wiek dziecka", "Marka"],
        "children": [
            {"name": "Wózki i foteliki", "custom_fields": ["Marka", "Model", "Przedział wagowy"]},
            {"name": "Zabawki", "custom_fields": ["Wiek dziecka", "Marka"]},
            {"name": "Ubranka dziecięce", "custom_fields": ["Rozmiar (cm)", "Płeć"]},
        ],
    },
    {
        "name": "Usługi i Korepetycje",
        "order": 8,
        "custom_fields": ["Forma realizacji (stacjonarnie/online)", "Doświadczenie"],
        "children": [
            {"name": "Korepetycje i szkolenia", "custom_fields": ["Przedmiot", "Poziom nauczania", "Tryb (online/stacjonarnie)"]},
            {"name": "Remonty i budowa", "custom_fields": ["Zakres prac", "Dostępność terminów"]},
            {"name": "Serwis IT i naprawy", "custom_fields": ["Rodzaj sprzętu", "Dojazd do klienta"]},
        ],
    },
    {
        "name": "Oddam za darmo",
        "order": 9,
        "custom_fields": ["Sposób odbioru"],
        "children": [
            {"name": "Meble i wyposażenie za darmo", "custom_fields": ["Wymiary", "Piętro / Winda"]},
            {"name": "Elektronika i inne za darmo", "custom_fields": ["Stan techniczny"]},
        ],
    },
]


class Command(BaseCommand):
    help = "Zasila i aktualizuje drzewo kategorii oraz podkategorii"

    def handle(self, *args, **kwargs):
        created_count = 0
        for cat_data in CATEGORIES_TREE:
            parent_slug = slugify(cat_data["name"])[:50].rstrip("-")
            parent_obj, created = Category.objects.update_or_create(
                slug=parent_slug,
                defaults={
                    "name": cat_data["name"][:50],
                    "parent": None,
                    "order": cat_data["order"],
                    "custom_fields": cat_data.get("custom_fields", []),
                },
            )
            if created:
                created_count += 1

            for idx, sub_data in enumerate(cat_data.get("children", []), start=1):
                raw_sub_slug = slugify(f"{cat_data['name']}-{sub_data['name']}")
                sub_slug = raw_sub_slug[:50].rstrip("-")
                _, sub_created = Category.objects.update_or_create(
                    slug=sub_slug,
                    defaults={
                        "name": sub_data["name"][:50],
                        "parent": parent_obj,
                        "order": idx,
                        "custom_fields": sub_data.get("custom_fields", []),
                    },
                )
                if sub_created:
                    created_count += 1

        self.stdout.write(self.style.SUCCESS(f"Gotowe! Utworzono {created_count} nowych kategorii/podkategorii oraz zaktualizowano kolejność."))