<p>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/brand/banner-dark.svg">
    <img alt="Forum Problem Finder" src="docs/brand/banner-light.svg" width="100%">
  </picture>
</p>

[![Tester](https://img.shields.io/github/actions/workflow/status/MelkerHaggander/forum-problem-finder/tests.yml?branch=main&label=tester)](https://github.com/MelkerHaggander/forum-problem-finder/actions/workflows/tests.yml)
[![Senaste versionen](https://img.shields.io/github/v/release/MelkerHaggander/forum-problem-finder?label=version)](https://github.com/MelkerHaggander/forum-problem-finder/releases/latest)
[![Python 3.11 till 3.14](https://img.shields.io/badge/python-3.11_till_3.14-blue)](#installera-själv)
[![Licens: MIT](https://img.shields.io/badge/licens-MIT-blue)](LICENSE)

Forum Problem Finder läser diskussioner i forum på nätet och hittar problemen som folk beskriver. Det räknar hur många som har varje problem, bedömer hur hårt de drabbas och skriver en rapport där varje påstående länkar till sin källa.

Det väljer forumen själv, från Hacker News, Lemmy, GitHub och 44 fristående forum, eller läser dina egna filer. Det är gratis, har öppen källkod och körs på din dator. Du kopplar in en AI-tjänst med din egen nyckel och bestämmer vad en analys får kosta.

[Installera](#installera) och följ sedan guiden till [din första analys](#din-första-analys). [Read in English](README.md).

<p>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/report-sv-dark.png">
    <img alt="Översikten i en rapport: rangordnade problem, vart och ett med en rad prickar, antal personer, allvar och underlag" src="docs/images/report-sv.png">
  </picture>
</p>

*Översikten i en rapport, här från det inbyggda exemplet. Texterna i det är påhittade. Varje prick är en person och varje kapsel är en diskussion.*

## Vad du kan fråga

| Du frågar | Du får |
|:---|:---|
| **Hitta problem.** "De tio vanligaste och allvarligaste administrativa problemen bland sjuksköterskor det senaste året." | En rangordnad lista med belägg, orsaker, konsekvenser och befintliga lösningar |
| **Undersök ett problem.** "Sjuksköterskor måste dokumentera samma sak två gånger." | Ett besked: stöds, delad bild, talar emot eller otillräckligt underlag |

Det hittar också problem som ingen kallar problem, till exempel "satt kvar en timme efter passet igen för att skriva klart journalen".

## Installera

Du behöver Windows, macOS eller Linux, ungefär 1 GB ledigt på disken och 4 GB minne. Du behöver inte vara administratör, och Python hämtas åt dig om du saknar det.

Välj ett av två sätt. Båda ger samma resultat.

### Låt en AI installera det

Det här är lättast om du redan använder en AI som kan köra kommandon på din dator, till exempel Claude Code, Codex, Cursor eller GitHub Copilot. En vanlig AI-chatt fungerar också. Den säger då vad du skall skriva, ett kommando i taget.

1. Öppna AI:n på din egen dator. Det spelar ingen roll i vilken mapp.
2. Kopiera prompten nedan med knappen i rutans hörn. Klistra in den och skicka.
3. AI:n tittar på din dator, säger vad den tänker installera och väntar på ditt ja. Allt som den installerar står under [Installera själv](#installera-själv). Vill den installera eller ändra något annat, fråga varför först.
4. När verktyget är öppet i webbläsaren, fortsätt med [din första analys](#din-första-analys).

Klistra aldrig in en API-nyckel i chatten med AI:n. Du skriver in den i verktyget.

```text
Installera Forum Problem Finder på min dator och starta det, så att det öppnas i min webbläsare.

Om verktyget
Det är gratis, har öppen källkod och körs på min egen dator. Dess enda officiella adress är
https://github.com/MelkerHaggander/forum-problem-finder
Det behöver Windows, macOS eller Linux, ungefär 1 GB ledigt på disken och 4 GB minne. Det behöver
inte administratörsrättigheter.

Så skall du arbeta
- Svara på det språk jag skriver på, med enkla ord. Jag kan vara ny på det här.
- Ta först reda på det du behöver veta om min dator, utan att ändra något. Berätta sedan på några
  rader vad du tänker installera och var, och vänta på mitt ja.
- Använd kommandona nedan precis som de står. Paket med liknande namn på PyPI och npm är andra
  program.
- Kan du inte köra kommandon på min egen dator, till exempel för att du körs i molnet, så förklara
  hur jag öppnar en terminal. Ge mig sedan ett kommando i taget och vänta på vad det svarade.
- Går något fel, visa mig felet och förklara det innan du försöker med något annat. Kom inte runt
  det med administratörsrättigheter, avstängda säkerhetsinställningar eller raderade filer.
- Be mig aldrig om en API-nyckel eller ett lösenord, och öppna inte filer som innehåller sådana.
  Jag skriver in min nyckel i verktyget själv.
- Starta ingen analys åt mig, eftersom det kostar pengar. Det inbyggda exemplet är gratis.

Steg
1. Ta reda på systemet, det lediga utrymmet på disken och om uv är installerat: uv --version
2. Saknas uv, installera det med dess officiella installationsprogram.
   Windows, i PowerShell:
   powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
   macOS och Linux:
   curl -LsSf https://astral.sh/uv/install.sh | sh
3. Installera verktyget:
   uv tool install --python 3.13 "forum-problem-finder @ https://github.com/MelkerHaggander/forum-problem-finder/releases/latest/download/forum-problem-finder.zip"
4. Kontrollera det. fpf --version svarar med ett nummer. fpf doctor går igenom installationen. Det
   slutar med en felkod eftersom API-nyckeln saknas. Det är väntat i det här läget.
5. Starta det med fpf, i ett eget terminalfönster eller på något annat sätt som håller det igång
   när du är klar. Det öppnar min webbläsare på en adress som börjar med http://127.0.0.1. Öppnas
   ingen webbläsare, ge mig adressen.

Bra att veta
- En terminal som var öppen före steg 2 hittar inte uv eller fpf. Öppna en ny, eller använd hela
  sökvägen: %USERPROFILE%\.local\bin på Windows, ~/.local/bin på macOS och Linux. Hittar inte
  heller en ny terminal dem, kör uv tool update-shell och öppna en till.
- Startar fpf något annat program, använd forum-problem-finder i stället. Det är samma kommando.

När det är igång, berätta för mig
- att "Visa ett exempel" på startsidan visar en färdig rapport, utan nyckel och utan kostnad,
- att en egen analys kräver en nyckel från en AI-tjänst, att jag lägger in den på sidan
  Inställningar och att verktyget visar den väntade kostnaden innan jag startar,
- hur jag startar verktyget igen (fpf), stänger det (Ctrl+C i dess fönster), uppdaterar det
  (uv tool upgrade forum-problem-finder) och tar bort det (uv tool uninstall forum-problem-finder).

Du är klar när startsidan är öppen i min webbläsare. Kommer du inte så långt, berätta var det tog
stopp och vad jag kan göra.
```

### Installera själv

**1. Installera [uv](https://docs.astral.sh/uv/).** Det hämtar verktyget, håller det skilt från andra program och uppdaterar det.

På Windows, öppna PowerShell från startmenyn och kör:

```powershell
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
```

På macOS eller Linux, öppna terminalen och kör:

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
```

**2. Öppna ett nytt terminalfönster** och installera verktyget. Det gamla fönstret hittar inte uv.

```bash
uv tool install --python 3.13 "forum-problem-finder @ https://github.com/MelkerHaggander/forum-problem-finder/releases/latest/download/forum-problem-finder.zip"
```

**3. Starta det.** Webbläsaren öppnas. Låt terminalfönstret vara öppet medan du använder verktyget och stäng verktyget med Ctrl+C.

```bash
fpf
```

Nästa gång behöver du bara det sista kommandot.

### Uppdatera eller ta bort det

Stäng verktyget först. Det här hämtar den senaste versionen. Vad som är nytt står i [ändringsloggen](CHANGELOG.md) (på engelska).

```bash
uv tool upgrade forum-problem-finder
```

Det här tar bort verktyget. Dina analyser, inställningar och nycklar är kvar, om du vill installera det igen.

```bash
uv tool uninstall forum-problem-finder
```

## Din första analys

<p>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/start-sv-dark.png">
    <img alt="Startsidan: en mening med luckor att fylla i och den väntade kostnaden bredvid startknappen" src="docs/images/start-sv.png">
  </picture>
</p>

1. **Titta på exemplet.** Tryck på *Visa ett exempel* på startsidan. Det tar några sekunder, kräver ingen nyckel och kostar ingenting.
2. **Koppla in en AI-tjänst.** Öppna *Inställningar*, välj en tjänst och följ länken för att skapa en nyckel där. Klistra in nyckeln i verktyget, inte i en chatt, och tryck på *Spara och testa nyckeln*. Testet kostar ingenting. Anthropic är förvalt. OpenAI kostar ungefär en tredjedel så mycket. Groq har en gratisnivå, men dess dagsgränser gör att en standardanalys tar ungefär fem dagar.
3. **Skriv din fråga.** Välj *Hitta problem* om du känner till området men inte dess problem. Välj *Undersök ett problem* om du har ett i tankarna och vill veta om andra också har det.
4. **Se kostnaden och starta.** Raden längst ner visar den väntade kostnaden. Första gången godkänner du också att utvalda texter skickas till AI-tjänsten. Tryck sedan på *Starta analysen*.
5. **Låt det arbeta.** Sidan visar varje steg. Att hämta texterna tar 1 till 12 minuter, och AI-tjänsten behöver tid utöver det. Du kan stänga fliken, men inte terminalfönstret. Du kan stoppa och fortsätta senare utan att betala två gånger.
6. **Läs rapporten** i webbläsaren, eller ladda ner den som PDF, Markdown eller JSON. Du hittar den igen under *Tidigare analyser*.

### Frågor som fungerar bra

- Nämn målgruppen. "Elektriker med egen firma" ger bättre forum än "företag".
- Skriv ett problem som du skulle berätta det för en kollega, och ta ett i taget.
- Börja med *Snabb* under *Fler inställningar*, *Analysdjup*. Det kostar minst och visar om forumen talar om ämnet över huvud taget.

### Två saker att veta första gången

Med Anthropic kan du logga in i stället för att skapa en nyckel. Kör det här en gång och kryssa sedan i *Använd min inloggning* i inställningarna:

```bash
ant auth login   # or set ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart
```

Den första riktiga analysen laddar också ner en liten modell som jämför meningar (35 MB, och 135 MB till för andra språk än engelska). Den körs på din dator och skriver ingen text.

## Så läser du rapporten

<p>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/problem-sv-dark.png">
    <img alt="Ett problem i en rapport: personerna som prickar, en tabell över hur hårt det drabbar dem och citat med källor" src="docs/images/problem-sv.png">
  </picture>
</p>

| I rapporten | Betyder |
|:---|:---|
| En prick | En person som beskriver problemet. Färgen visar hur hårt den personen drabbas. |
| En kapsel | En diskussion. Många kapslar betyder att problemet kommer upp på många ställen. |
| En liten siffra efter en mening | Citatet som meningen bygger på. Källan under citatet öppnar diskussionen. |
| Allvar | 0 till 100, efter vad folk säger att de förlorar i tid, pengar, produktivitet eller hälsa, och hur varaktigt det är. Bara en arg ton ger ett lågt värde. |
| Underlag | Svagt, medelstarkt eller starkt, efter hur många personer och diskussioner det finns. *Starkt* betyder minst 10 personer i 5 diskussioner. |
| Poäng | Frekvens, allvar, konsekvenser och spridning tillsammans. Den avgör ordningen. |

AI-modellerna läser och formulerar. Alla siffror är vanlig räkning, som beskrivs i [metoden](docs/method.md) (på engelska).

## Vad det kostar

Verktyget kostar ingenting. Du betalar din AI-tjänst för varje analys. Väntad kostnad i USD, med djupanalys av tio problem:

| Djup | Lästa texter | Anthropic, hitta problem | Anthropic, ett problem | OpenAI, hitta problem | OpenAI, ett problem |
|:---|---:|---:|---:|---:|---:|
| Snabb | 400 | 1,14 | 0,34 | 0,32 | 0,11 |
| Standard | 2&nbsp;000 | 1,52 | 0,71 | 0,51 | 0,30 |
| Djupgående | 8&nbsp;000 | 2,94 | 2,13 | 1,22 | 1,01 |

Det är uppskattningar från listpriser den 24 december 2026, med en gissning för det dolda resonemang som leverantörerna tar betalt för. Räkna med mellan 0,6 och 1,8 gånger så mycket.

**Budgeten är en hård gräns.** Den är 2 USD från början, och du kan ändra den. Analysen pausar innan gränsen passeras. Räcker budgeten inte till det valda djupet läser verktyget färre texter och säger det.

## Vad resultaten kan och inte kan säga

- De som skriver på forum är inget urval av befolkningen, och missnöjda skriver mer. Rapporten räknar personer i underlaget. Den säger aldrig hur vanligt ett problem är i allmänhet.
- Vissa ämnen är tunna i de här forumen, till exempel arbete i vården. Rapporten säger då att underlaget är svagt.
- Texter från de flesta av forumen får inte användas i affärer utan tillstånd. Varje rapport säger vad som gäller för dess texter.
- Modellen läser de mest lovande texterna, inte alla. Ett slumpurval av resten visar hur mycket som kan ha missats.
- Varje citat jämförs ordagrant med källan, och varje påstående kontrolleras av en andra modell. Det minskar risken för fel men tar inte bort den. Följ länkarna innan du agerar på något viktigt.
- Testtexterna bakom [mätresultaten](docs/results.md) är påhittade och märkta av AI-assistenten som byggde verktyget. Ingen oberoende person har kontrollerat dem.
- Utvecklaren har inte mätt AI-modellerna, eftersom inga betalda anrop var tillåtna. Kör `fpf benchmark` för att mäta dina på märkta texter. Det kostar ungefär 0,35 USD.
- Hacker News, Lemmy och de fristående forumen är testade på riktigt. GitHub är mest testat mot en simulerad server.

## Varifrån texterna kommer

Verktyget väljer källor och forum efter din fråga och hämtar diskussionerna själv. Det behövs varken konto eller nyckel för det.

| Källa | Bra för |
|:---|:---|
| Hacker News | Teknik, arbetsliv, företag, pengar, vetenskap |
| 44 fristående forum | Ett ämne var, till exempel bilar, bokföring, smarta hem eller arbete till sjöss |
| Lemmy, 88 grupper | Vardag, jobb, pengar, hälsa, hobbyer och teknik |
| GitHub | Felanmälningar och önskemål om program och prylar |
| Dina egna filer | Vilket annat forum som helst. Fungerar bäst på engelska och svenska. |

Det använder bara gränssnitt som webbplatserna själva har öppnat för program, och läser varje forums regler först. Forumen är på engelska och handlar mest om teknik, hobbyer och vardag. Du kan fråga och få rapporten på svenska, men citaten är på engelska. Du kan stänga av källor, ange andra forum eller [importera egna filer](docs/own-files.md). [Källorna](docs/sources.md) berättar hur forumen valdes, vad de tillåter och vad som valdes bort. Båda sidorna är på engelska.

## Dina uppgifter

Analyser, importerade filer och inställningar ligger i en mapp på din dator som bara ditt användarkonto kan öppna. *Inställningar* visar var den finns. API-nycklar sparas i datorns nyckelring.

| Skickas till | Vad |
|:---|:---|
| AI-tjänsten | Din fråga och de texter som valts ut för läsning, utan användarnamn, mailadresser och telefonnummer |
| Forumen | Vilka listor och diskussioner som skall hämtas. Hacker News och GitHub får också sökorden. |

Verktyget har inget eget konto och skickar ingen statistik om hur du använder det.

## När något inte fungerar

| Vad som händer | Gör så här |
|:---|:---|
| `uv` eller `fpf` känns inte igen | Stäng terminalfönstret och öppna ett nytt. Räcker inte det, kör `uv tool update-shell` och öppna ett till. |
| `fpf` startar något annat program | Använd `forum-problem-finder` i stället. Det är samma kommando. |
| Ingen webbläsare öppnas | Kopiera adressen i terminalfönstret till webbläsaren. |
| Analysen är pausad | Sidan säger varför, till exempel att budgeten är slut eller att AI-tjänsten har en dagsgräns. Ändra det och fortsätt där den stannade. |
| Forumen gav för lite | Vidga ämnet eller perioden, ange egna forum under *Fler inställningar* eller importera filer. |
| Något annat | Kör `fpf doctor`. Det kontrollerar mappar, nycklar, modeller och källor och kostar ingenting. |

Sitter du fast ändå? [Fråga i Discussions](https://github.com/MelkerHaggander/forum-problem-finder/discussions) eller [anmäl ett fel](https://github.com/MelkerHaggander/forum-problem-finder/issues/new/choose). Det går bra att skriva på svenska.

## Från terminalen

Allt går också att göra utan webbläsaren. `fpf KOMMANDO --help` visar alla val.

| Kommando | Gör |
|:---|:---|
| `fpf` | Startar verktyget i webbläsaren |
| `fpf analyze --area "Vård" --audience "Sjuksköterskor"` | Hittar problem och sparar rapporten i mappen du står i |
| `fpf analyze --problem "Sjuksköterskor dokumenterar samma sak två gånger"` | Undersöker ett problem |
| `fpf analyze --area "Bokföring" --source discourse --forum forum.manager.io` | Läser bara de fristående forumen, och det här säkert |
| `fpf import FILER` | Importerar egna filer, som sedan används med `--data` |
| `fpf analyze --demo` | Kör exemplet och sparar rapporten |
| `fpf benchmark` | Mäter dina AI-modeller |
| `fpf doctor` | Kontrollerar installationen |

## Dokumentation

Sidorna är på engelska.

| Sida | Om |
|:---|:---|
| [Exempelrapport](docs/example-report.md) | Från det inbyggda exemplet. Texterna i den är påhittade. |
| [Källor](docs/sources.md) | Forumen, deras regler och gränser, hur de väljs och vad som valdes bort |
| [Egna filer](docs/own-files.md) | Filformat, rättigheter och integritet, och åtkomst till Reddit för den som redan har det |
| [Metod](docs/method.md) | Hur texter väljs ut och hur frekvens, allvar och ordning räknas fram |
| [Mätresultat](docs/results.md) | Uppmätt kvalitet, hastighet, minne och kostnad |
| [Beslut](docs/decisions.md) | Modeller, leverantörer och metoder, med skäl och alternativ |
| [Arkitektur](docs/architecture.md) | Delar, lagring, fortsättning efter avbrott, säkerhet och hur man bygger ut |

## Bidra

Felanmälningar, förslag på forum och kod är välkomna. [Bidra](CONTRIBUTING.md) berättar hur du sätter upp projektet och hur en bra ändring ser ut. Anmäl säkerhetshål [privat](SECURITY.md). Båda sidorna är på engelska, men du kan skriva på svenska.

## Licens

[MIT](LICENSE). Typsnitten har egna fria licenser, som ligger bredvid dem. Biblioteken har sina, bland dem fpdf2 med LGPL 3.0.
