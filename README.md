# HYXI Energieplanner (versie 0.5.8, test)

Een Home Assistant-integratie die je HYXI-thuisbatterij per kwartier plant op
stroomprijs, zonneprognose en je eigen verbruik. Het plan wordt uitgevoerd via
de actie `hyxi_cloud.set_battery_mode` van de integratie
[ha-hyxi-cloud](https://github.com/Veldkornet/ha-hyxi-cloud). De HYXI-integratie
blijft dus de enige die met de omvormer praat.

**Status:** eerste testversie. De code is getest met een Home Assistant-testomgeving
(2026.10.4), niet op een echte HYXI. Gebruik eerst de testmodus.

## Wat hij doet

- **Plannen**: elk kwartier, en direct als er nieuwe prijzen zijn, berekent hij de
  goedkoopste route voor de batterij tot de laatste bekende prijs (standaard maximaal 48 uur,
  instelbaar). Daarbij telt hij mee: inkoop- en terugleverprijs, laad- en
  ontlaadrendement, slijtagekosten, je backup-reserve en de vermogensgrenzen.
- **Uitvoeren**: elke 15 seconden kiest hij een van vier acties en stuurt die naar
  de HYXI, alleen als er iets verandert:
  - *Laden uit net*: in goedkope kwartieren.
  - *Ontladen naar net*: in dure kwartieren, als terugleveren loont.
  - *Vasthouden*: de batterij doet niets en bewaart haar energie voor later.
    Bij onverwacht zonne-overschot wordt het overschot toch opgeslagen.
  - *Eigen verbruik*: de batterij volgt het huis.
- **Veilig terugvallen**: geen plan, geen SOC of verouderde data betekent eigen
  verbruik. Onder de reserve ontlaadt hij nooit. Uitzetten geeft de batterij
  terug aan de omvormer.

## Installeren

1. Zorg dat de HYXI-integratie lokaal via Modbus werkt, met **Apparaatcontrole
   en -bescherming inschakelen** aan (Engels: *Enable Device Control &
   Protection*). Dat staat bij **Instellingen → Apparaten en diensten → HYXI →
   tandwiel** naast *HYXI Modbus (…)*.
2. Zet de Energy Manager van de HYXI-integratie uit: open het apparaat **Energy
   Manager**, en zet onder *Configuratie* de schakelaar **Energiebeheer** uit.
   De sensor *EM-status* toont dan `disabled`. Gebruik **niet** *Schakel apparaat
   uit* in het menu met de drie puntjes: dat schakelt het hele apparaat in Home
   Assistant uit, niet de Energy Manager zelf. Staat Energiebeheer aan, dan
   weigert de HYXI-integratie de commando's van de planner en toont de planner
   de status *HYXI Energy Manager staat aan*.
3. Installeer via **HACS** (aangepaste repository
   `https://github.com/MEOoms/ha-hyxi-planner`, type Integratie) en herstart.
   Zonder HACS: kopieer de map `custom_components/hyxi_planner` naar de map
   `custom_components` van je Home Assistant en herstart.
4. **Instellingen > Apparaten en diensten > Integratie toevoegen > HYXI
   Energieplanner** en loop de wizard door.

Alles uit de wizard pas je later aan via **Configureren** op de integratie. Daar
staat ook **Geavanceerd** voor de fijnafstelling.

## De wizard

Welke sensor je waar kiest, staat per stap in [docs/SENSOREN.md](docs/SENSOREN.md).

| Stap | Wat je invult |
| :--- | :--- |
| Doel | Kosten besparen, of zo veel mogelijk eigen verbruik. Optioneel een backup-reserve in %. |
| Batterij | HYXI-omvormer, SOC-sensor (wordt herkend), bruikbare capaciteit, maximaal laad- en ontlaadvermogen, SOC-grenzen. |
| Sensoren | Netvermogen (P1), huisverbruik en zonneprognose. Waar mogelijk ingevuld vanuit het Energy-dashboard. |
| Zonnepanelen afknijpen | Optioneel: de begrenzing van de PV-omvormer (bijvoorbeeld SolarEdge in %), het productievermogen en het maximale vermogen (10000 W). |
| Prijzen | Afname en teruglevering apart: per richting een prijssensor (voorgesteld uit het Energie-dashboard), met optioneel opslag, energiebelasting en btw. Plus kwartier- of uurprijs. |

### Netvermogen in jouw opstelling

Gebruik **Netvermogen** van de Slimmelezer (P1-meter,
`sensor.energy_grid_slimmelezer_power_consumed_slimmelezer_power_produced_net_power`):
in W, afname positief. Zet **Netvermogen omdraaien** bij Geavanceerd dan **uit**.
Het Netvermogen van de HYXI zelf meet hetzelfde, maar met teruglevering positief.

### Huisverbruik in jouw opstelling

Het huis en de SolarEdge hangen samen op de backup-uitgang van de HYXI. Het
vermogen op die uitgang is dan *verbruik min SolarEdge*. Het echte verbruik is dus
dat vermogen plus de productie van de SolarEdge. Die template-sensor bestaat al:
*Huisverbruik netto AC power*
(`sensor.garage_hyxi_hybrid_inverter_huisverbruik_netto_ac_power`). Ter referentie
(Instellingen > Apparaten en diensten > Helpers > Template > Sensor):

```jinja
{{ states('sensor.hyxi_11902254700042_home_load') | float(0)
   + states('sensor.solaredge_i1_ac_power') | float(0) }}
```

Eenheid W, apparaatklasse *Vermogen*, toestandsklasse *Meting*. **Controleer het
teken**: 's nachts (SolarEdge op 0) moet de sensor gelijk zijn aan je
huisverbruik en positief zijn. De planner leert het verbruik per weekdag en uur
uit de geschiedenis van deze sensor, dus die moet een paar dagen lopen voordat de
prognose goed is. Tot die tijd rekent hij met een vast verbruik (standaard 400 W).

### Stroomprijzen: afname en teruglevering

De stap Stroomprijzen heeft twee gelijke delen:

| | Afname | Teruglevering |
| :--- | :--- | :--- |
| Prijssensor | verplicht | optioneel; leeg = dezelfde sensor als afname |
| Opslag (excl. btw) | optioneel | optioneel; negatief = terugleverkosten |
| Energiebelasting (excl. btw) | optioneel | optioneel |
| Btw | optioneel | optioneel |

Per richting: **prijs = (sensorprijs + opslag + energiebelasting) × (1 + btw)**.
Leeg laten is 0. Geeft je sensor al de echte prijs (all-in), laat dan alles leeg.
Beide sensoren worden voorgesteld uit de prijzen die je in het Energie-dashboard
bij *Elektriciteitsnet* hebt ingesteld. Zo pas je het zelf aan als je contract,
de belasting of de btw-regels veranderen.

Met een aparte terugleversensor plant de planner niet verder vooruit dan de
laatste bekende terugleverprijs.

### Herinnering bij de jaarwisseling

Op 31 december en 1 januari (om 9:00 en bij het opstarten) verschijnt een melding
in Home Assistant om energiebelasting en btw na te kijken, met de waarden die nu
zijn ingesteld. Die veranderen meestal per 1 januari.

### Herkende prijsformaten

Herkend worden sensoren met de prijzen als attribuut `raw_today`/`raw_tomorrow`
(Nord Pool custom, Energy Price Forecast EU), `raw_forecast` (geschatte prijzen
van Energy Price Forecast EU; bekende prijzen gaan altijd voor), `prices_today`/`prices_tomorrow`/`prices` (ENTSO-e, Frank
Energie en andere) of `forecast`/`data`. Voor de Nord Pool-integratie uit Home
Assistant zelf worden de prijzen via `nordpool.get_prices_for_date` opgehaald
(in €/MWh). Zie de sensor **Status**: als er geen prijzen gevonden worden, staat
dat in het attribuut *plan_fout*.

### Kwartier- of uurprijs

Bij Stroomprijzen kies je **Prijs per: Kwartier of Uur**, net als bij Frank Energie.
Bij *Uur* rekent de planner per heel uur met het gemiddelde van de kwartierprijzen
uit je prijssensor; een uur dat niet helemaal bekend is, valt weg. Levert de
sensor al uurprijzen, dan verandert er niets. Aanname: je leverancier rekent de
uurprijs als gemiddelde van de vier kwartierprijzen. Niet bij Frank nagevraagd.

### Energy Price Forecast EU

Voor afname: **Huidige consumentenprijs** (all-in; opslag, belasting en btw leeg
laten). Voor teruglevering kan **Prijsreeks** (de kale beursprijs) met je eigen
terugleveropslag of -kosten. Met `raw_forecast` plant de
planner ook over geschatte prijzen voorbij de bekende day-ahead-prijzen, tot de
planhorizon (standaard 48 uur). Die schattingen kunnen afwijken; elk nieuw plan
gebruikt de nieuwste schatting en de echte prijzen zodra die bekend zijn.

### Prijsvoorspelling: ontbrekende afnameprijzen aanvullen

Heeft je afnamesensor (bijvoorbeeld een all-in prijs) voor een deel van de
planhorizon nog geen prijs, dan kun je bij **Prijsvoorspelling** een sensor met
kale marktprijzen kiezen, zoals **Prijsreeks** van Energy Price Forecast EU (die
heeft ook `raw_forecast`, tot een paar dagen vooruit).

- De planner leidt zelf af hoe je afnameprijs uit de marktprijs volgt:
  *afnameprijs = factor × marktprijs + toeslag*. Dat haalt hij uit de kwartieren
  van de meest recente dag waarin beide prijzen bekend zijn (minstens 8).
  Bij Frank is dat bijv. 1,21 × marktprijs + (inkoopvergoeding + energiebelasting) × 1,21.
- Ligt een bekend kwartier meer dan 0,5 ct/kWh naast die lijn, dan wordt de
  voorspelling **niet** gebruikt. Status (attribuut `prijsvoorspelling`) zegt
  waarom, of welke omrekening hij gebruikt.
- Alleen kwartieren zonder afnameprijs worden aangevuld; bekende prijzen gaan altijd voor.
- De omrekening is zo goed als je afnamesensor zelf. Gebruik daarom bij voorkeur
  de echte prijs van je leverancier (bij Frank: *Huidige elektriciteitsprijs (All-in)*).
- De terugleverprijs heeft dit niet nodig: een terugleversensor met `raw_forecast`
  (zoals de Prijsreeks) wordt al gelezen, en zonder terugleversensor volgt de
  terugleverprijs de afnamebron, inclusief de aangevulde kwartieren.
- Voorspelde prijzen zijn op de tijdlijn gestreept.

## Zonnepanelen afknijpen

Optioneel, in te stellen in de wizard of later via Configureren → *Zonnepanelen
afknijpen*. Werkt als prijsbewaker, los van het plan, en kijkt elke tick naar de
prijs van dit kwartier en de P1-meter:

| Situatie | Wat de planner doet |
| :--- | :--- |
| Inkoopprijs negatief | Zon helemaal uit (0 %): afname uit het net levert dan geld op. |
| Terugleverprijs negatief | Zon zo ver terug dat er niets wordt teruggeleverd (mikt op ongeveer 100 W afname). De batterij laadt eerst wat ze kan. |
| Anders | Geen begrenzing (100 %). |

- Begrenzing in % is procent van het maximale vermogen dat je invult.
- Er wordt naar beneden afgerond, hooguit elke 30 seconden geschreven, en alleen
  bij een stap van minstens 3 %, of naar 0 of 100 %.
- In testmodus wordt niets geschreven; de sensor *Begrenzing zonnepanelen* laat
  zien wat de planner zou doen en waarom.
- Planner uit of testmodus aan: wat de planner begrensde, wordt teruggezet op 100 %.
- Het plan rekent mee: zon die bij een negatieve terugleverprijs nergens heen kan,
  kost niets, en bij een negatieve inkoopprijs rekent het plan zonder zon. In het
  plan-attribuut staat per kwartier `zon_afgeknepen_w`.

Niet getest op echte hardware. Of de SolarEdge-integratie de begrenzing direct
overneemt, en of vaak schrijven bezwaar heeft, moet in de praktijk blijken.

## Werkelijke besparing

Twee sensoren: **Bespaard vandaag** (om middernacht terug naar 0) en **Bespaard
totaal** (met attribuut `sinds_tekst`, de startdatum). De knop *Totale besparing
opnieuw beginnen* zet het totaal op 0 met vandaag als nieuwe startdatum.

Hoe het telt: bij elke P1-meting (en elke 15 seconden) vergelijkt de planner wat
je werkelijk van of naar het net stuurde met wat het zonder batterij was geweest
(netvermogen plus wat de batterij leverde, of min wat ze opnam), met de inkoop- en
terugleverprijs van dat kwartier. Laadverliezen tellen dus mee.

- Nodig: bij Sensoren een **batterijvermogen**-sensor en het juiste **teken**.
  Controleer 's avonds tijdens ontladen of de waarde positief is. Het teken van
  het HYXI-batterijvermogen over Modbus is volgens de HYXI-integratie zelf nog
  niet bevestigd.
- Laden vandaag voor morgen telt vandaag als kosten en morgen als besparing.
  Een losse dag kan dus negatief zijn; het totaal is wat telt.
- Alleen bij het doel *kosten besparen*.

## Minimaal huisverbruik

De planner leert je verbruik per uur uit de geschiedenis. Bij **Geavanceerd →
Minimaal huisverbruik** stel je een ondergrens in: de prognose komt daar nooit
onder. Standaard 300 W (laagste verbruik 400 W min 100 W marge). 0 = geen
ondergrens. **Vast verbruik zonder geschiedenis** (400 W) blijft gebruikt zolang
er nog geen geschiedenis is.

## Eerst testen

1. Laat **Testmodus** aan (standaard) en zet **Planner actief** aan.
2. Kijk een dag mee: **Huidige actie** laat zien wat hij zou sturen, **Plan** en
   het dashboard laten de komende kwartieren zien.
3. Test of de eigen-verbruiksmodus van de HYXI werkt: druk in de
   HYXI-integratie op *Self-Consume* en kijk of het netvermogen naar ongeveer 0
   gaat als het huis verbruikt. Zo niet, zet dan bij **Geavanceerd** *Eigen
   verbruik regelen door* op *Deze integratie via P1*.
4. Zet daarna **Testmodus** uit. Volg de eerste dagen **Wijkt af van plan**.

## Tijdlijnkaart

De integratie levert een eigen kaart mee: **HYXI Energieplanner** (`custom:hyxi-planner-card`).
Je hoeft niets apart te installeren; na een herstart staat hij in de kaartkiezer
(eventueel de browsercache verversen). De kaart toont op één tijdas:

- een balk met de geplande acties, met vermogen en duur (bijv. *Laden · 4,0 kW · 3 u*);
- de inkoopprijs;
- de zonneprognose en het verwachte verbruik;
- de geplande laadtoestand;
- een stippellijn voor nu en een doorlopende lijn bij elke dagwissel (00:00);
- onder de grafiek de verwachte kosten van het plan, de kosten zonder batterij,
  de verwachte besparing en wat er vandaag en in totaal is bespaard.

De tijdas begint om 00:00 vandaag (met de prijzen van eerder vandaag) en loopt
minstens tot het einde van de planhorizon, en verder zolang er prijzen bekend zijn. Waar nog geen plan is, is de balk grijs gearceerd met de reden
(*Verleden*, *Nog geen prijzen* of *Buiten planhorizon*); de prijs, de zonneprognose
en het verwachte verbruik lopen daar wel door, zolang ze bekend zijn.
Beweeg over de kaart voor de details per kwartier.

![Tijdlijnkaart met voorbeelddata](docs/tijdlijnkaart.png)

```yaml
type: custom:hyxi-planner-card
title: Plan      # leeg laten voor geen titel
hours: 48        # optioneel: hoogstens zoveel uur tonen (standaard: automatisch)
costs: false     # optioneel: kosten en besparing verbergen
```

## Dashboard

`dashboard/hyxi_planner_dashboard.yaml` is een dashboard met alleen standaardkaarten:
een overzicht (werkt hij, wat doet hij, plan voor de komende kwartieren, SOC echt
tegen gepland) en een apart tabblad voor de bediening.

## Aannames en wat nog niet getest is

- De commando's lopen via `hyxi_cloud.set_battery_mode` (versie 1.7.x). Laden en
  ontladen zetten een vast vermogen. *Eigen verbruik* zet de omvormer terug in
  zijn eigen modus.
- De zonneprognose gebruikt dezelfde bron als het Energy-dashboard. Aanname: elke
  tijd in de prognose is het begin van een periode. Getest is alleen dat een lege
  prognose werkt. Een echte Forecast.Solar- of Solcast-prognose (Solcast Solar is wat Marcel gebruikt) is nog niet getest.
- De prijsformaten zijn getest met voorbeelddata, niet met jouw echte sensor. De
  route via de Nord Pool-integratie van Home Assistant zelf is nog niet getest.
- Prijzen: de planner rekent met wat je per richting invult en weet zelf niets
  van contracten, belasting of btw-regels. Laat je de terugleversensor leeg en
  is je afnamesensor all-in, dan is de terugleverprijs die all-in prijs plus wat
  je bij teruglevering invult. Dat is meestal te hoog: kies dan een sensor met
  de kale beursprijs voor teruglevering.
- Veiligheid: is een terugleversensor gekozen maar geeft die geen prijzen, dan
  maakt de planner **geen plan** (de batterij gaat op eigen verbruik) in plaats
  van met de afnameprijs te rekenen. Is de terugleverprijs in een kwartier gelijk
  aan of hoger dan de inkoopprijs, dan staat er een waarschuwing in het attribuut
  *prijs_waarschuwing* van de sensor **Status** (ook op het dashboard). Met
  salderen kan dat kloppen; zonder salderen wijst het meestal op een instelfout.
- Instellingen van voor 0.5.0 worden bij de update omgezet. Kon dat niet precies
  (all-in zonder terugleversensor), dan krijg je een melding om de
  terugleverprijs te controleren.
- Restwaarde: energie die aan het eind van de planhorizon nog in de batterij zit,
  telt mee voor 90 % van de gemiddelde inkoopprijs (na ontlaadverlies en
  slijtage).

## Volgende versies

Gedaan: 0.2 tijdlijnkaart, 0.3 zonnepanelen afknijpen, 0.4 werkelijke besparing,
kwartier- of uurprijs, minimaal huisverbruik en de sensorenlijst; 0.5 afname en
teruglevering elk met eigen sensor, opslag, belasting en btw.

Mogelijk later:
- de afname-doelwaarde bij afknijpen laten afhangen van de prijzen, en fijnere stappen;
- ideeën uit de HAEO-vergelijking, zoals netafname regelen bij laden uit het net
  en een reserve als kosten in plaats van harde grens.

## Tests

```
pip install pytest-homeassistant-custom-component
pytest
```
