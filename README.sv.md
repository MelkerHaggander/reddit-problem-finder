# Reddit Problem Finder

[Read in English](README.md)

Beskriv vad du vill veta. Verktyget läser diskussioner från Reddit, hittar problemen som folk beskriver, räknar hur många som har dem, bedömer hur allvarliga de är och skriver en rapport där varje påstående har en källa.

Det är gratis, har öppen källkod och körs på din egen dator. Du betalar bara för AI-modellen som du kopplar in, och du sätter själv gränsen.

![Översikten i en rapport: tio rangordnade problem med en rad prickar under varje](docs/images/report-sv.png)

*Översikten i rapporten, här från demon. Texterna i den är påhittade. Varje prick är en person och varje kapsel en diskussion. Ju mörkare prick, desto hårdare drabbad är personen.*

| Du frågar | Du får |
|---|---|
| **Hitta problem.** "De tio vanligaste och allvarligaste administrativa problemen bland sjuksköterskor det senaste året." | En rangordnad lista med belägg, orsaker, konsekvenser och befintliga lösningar |
| **Undersök ett problem.** "Sjuksköterskor måste dokumentera samma sak två gånger." | Ett besked: stöds, delad bild, talar emot eller otillräckligt underlag |

Det hittar också problem som folk inte kallar problem, till exempel "satt kvar en timme efter passet igen för att skriva klart journalen".

## Innan du börjar: underlaget

**Verktyget laddar inte ner något från Reddit på egen hand.** Reddit har stängt sitt öppna API för nya användare och det som finns kvar stängs i mars 2027. Du importerar filer som du har rätt att använda, eller kopplar in din egen godkända API-åtkomst. Läs [Getting Reddit material](docs/reddit-access.md).

Du kan prova allt utan underlag, nyckel eller kostnad. Demon använder påhittade texter.

## Installera

Du behöver Windows, macOS eller Linux, ungefär 1 GB ledigt på disken och 4 GB minne. Installera först [uv](https://docs.astral.sh/uv/), som också hämtar Python om du saknar det.

Windows, i PowerShell:

```powershell
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
```

macOS och Linux:

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
```

Öppna ett nytt terminalfönster och installera verktyget:

```bash
uv tool install --python 3.13 "reddit-problem-finder @ https://github.com/MelkerHaggander/reddit-problem-finder/archive/refs/heads/main.zip"
```

Starta. Webbläsaren öppnas.

```bash
rpf
```

Uppdatera senare:

```bash
uv tool upgrade --reinstall reddit-problem-finder
```

uv kan svara *Nothing to upgrade* även när den har hämtat nyare kod.

## Första analysen

![Startsidan: en mening med luckor att fylla i och den väntade kostnaden bredvid startknappen](docs/images/start-sv.png)

1. **Prova demon.** Den visar hela flödet på några sekunder.
2. **Lägg in en nyckel** på sidan *Inställningar*. Anthropic är det rekommenderade valet. Nyckeln sparas i datorns nyckelring.
3. **Importera underlag** på sidan *Underlag*. JSON, JSON Lines och CSV fungerar, även packade som `.zst` eller `.gz`.
4. **Beskriv din fråga.** Bara frågan och perioden krävs. Den väntade kostnaden visas innan du startar.
5. **Följ arbetet.** Du kan stoppa och fortsätta när du vill utan att betala två gånger.
6. **Läs rapporten** i webbläsaren eller ladda ner den som PDF, Markdown eller JSON.

Med Anthropic kan du logga in i stället för att skapa en nyckel. Kör detta en gång och kryssa sedan i *Använd min inloggning* i inställningarna:

```bash
ant auth login   # or set ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart
```

Den första riktiga analysen laddar ner en liten modell som jämför meningar (35 MB, och 135 MB till för andra språk än engelska). Den körs på din dator och skriver ingen text.

## Kostnad

Verktyget, databasen och driften kostar ingenting. Du betalar din AI-leverantör för varje analys. Väntad kostnad i USD, med djupanalys av tio problem:

| Djup | Lästa texter | Anthropic, hitta problem | Anthropic, ett problem | OpenAI, hitta problem | OpenAI, ett problem |
|---|---|---|---|---|---|
| Snabb | 400 | 1,14 | 0,34 | 0,32 | 0,11 |
| Standard | 2 000 | 1,52 | 0,71 | 0,51 | 0,30 |
| Djupgående | 8 000 | 2,94 | 2,13 | 1,22 | 1,01 |

Det är uppskattningar från listpriser den 24 december 2026, med en gissning för det dolda resonemang som leverantörerna tar betalt för. Räkna med mellan 0,6 och 1,8 gånger så mycket. Underlagets storlek spelar ingen roll, bara djupet. **Budgeten du sätter (2 USD från början) är en hård gräns:** analysen pausar innan den passeras. Räcker budgeten inte till det valda djupet läser verktyget färre texter och säger det. Groq har en gratisnivå, men dess dagsgränser gör att en standardanalys tar ungefär fem dagar.

## Bra att veta om resultaten

- Reddit-användare är inget urval av befolkningen, och missnöjda skriver mer. Rapporten räknar personer i underlaget. Den säger aldrig hur vanligt ett problem är i allmänhet.
- Modellen läser de mest lovande texterna, inte alla. Ett slumpurval av resten visar hur mycket som kan ha missats.
- Varje citat jämförs ordagrant med källan och varje påstående kontrolleras av en andra modell. Det minskar risken för fel men tar inte bort den. Följ länkarna innan du agerar på något viktigt.
- Testtexterna bakom [mätresultaten](docs/results.md) är påhittade och märkta av AI-assistenten som byggde verktyget. Ingen oberoende person har kontrollerat dem.
- Utvecklaren har inte mätt AI-modellerna, eftersom inga betalda anrop var tillåtna. Kör `rpf benchmark` för att mäta dina på märkta texter. Det kostar ungefär 0,35 USD.
- Kopplingen till Reddits API är bara testad mot en simulerad server.

## Mer

Allt går också att köra från terminalen. `rpf --help` visar kommandona, till exempel `rpf import`, `rpf analyze` och `rpf doctor`.

Resten av dokumentationen är på engelska: [skaffa Reddit-material](docs/reddit-access.md), [metod](docs/method.md), [mätresultat](docs/results.md), [beslut och skäl](docs/decisions.md), [arkitektur](docs/architecture.md), [exempelrapport](docs/example-report.md).

Licens: [MIT](LICENSE).
