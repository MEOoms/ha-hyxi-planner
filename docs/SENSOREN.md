# Welke sensor waar? (opstelling Marcel)

Een spiekbriefje bij de wizard en bij **Configureren** van de HYXI Energieplanner.
Het geldt voor deze opstelling:

- het net op de grid-poort van de HYXI all-in-one;
- het huis en de SolarEdge samen op de backup-uitgang van de HYXI;
- de HYXI lokaal via Modbus met de HYXI-integratie (Veldkornet, v1.7.x);
- de SolarEdge via SolarEdge Modbus Multi;
- de P1-meter via een SlimmeLezer (ESPHome);
- prijzen via Energy Price Forecast EU.

## Hoe je dit leest

- **Sensornaam**: de weergavenaam precies zoals de integratie hem maakt
  (Nederlands). Heb je een entiteit zelf hernoemd, dan zie je jouw naam.
- **Apparaat**: het apparaat waar de sensor op staat. **Subapparaat van**: het
  apparaat waaronder dat apparaat hangt (in HA: "Verbonden via").
- **Eenheid**: zoals HA hem toont.
- **Entity-id**: "bevestigd" = door jou getoond. "uit de code" = de
  HYXI-integratie zet de id zelf vast als `sensor.hyxi_<serienummer omvormer>_<sleutel>`,
  ook voor de batterijsensoren. Jouw `sensor.hyxi_11902254700042_home_load`
  bevestigt dat patroon. Alleen als je een id zelf hebt veranderd, wijkt hij af.

Zo vind je een entity-id: **Instellingen → Apparaten en diensten → Apparaten**,
open het apparaat, klik op de sensor en dan op het tandwiel. Daar staat
**Entiteit-ID**. In de wizard hoef je hem niet te typen: begin de sensornaam te
typen en kies de regel met het juiste apparaat eronder.

## De apparaten

| Apparaat | Subapparaat van | Integratie | Nodig voor de planner? |
| :--- | :--- | :--- | :--- |
| **HYXI Hybrid Inverter** | – | HYXI | Ja: het apparaat zelf, en Huisverbruik voor de template |
| **Battery 15023254200092** | HYXI Hybrid Inverter | HYXI | Ja: laadtoestand en batterijvermogen |
| **Energy Manager** | – | HYXI | Nee. **Moet uit staan**, anders weigert de HYXI de commando's van de planner |
| **HYXI Modbus Service** | – | HYXI | Nee |
| **Solaredge I1** | – | SolarEdge Modbus Multi | Ja: begrenzing en AC-vermogen |
| **Enhanced Dynamic Power Control** | Solaredge I1 | SolarEdge Modbus Multi | **Nee**, zie stap Zonnepanelen afknijpen |
| **Slimmelezer** (ruimte Meterkast) | – | ESPHome | Ja: netvermogen |
| **Energy Price Forecast EU NL** | – | Energy Price Forecast EU | Ja: prijzen |

## HYXI-namen: Nederlands en Engels

De documentatie van de HYXI-integratie is Engels, jouw Home Assistant Nederlands.
Deze tabel koppelt ze. De **sleutel** is de naam die de HYXI-documentatie en de
code gebruiken; hij zit ook in de entity-id.

| Nederlands (jouw HA) | Engels (HYXI-documentatie) | Sleutel | Apparaat | Entity-id |
| :--- | :--- | :--- | :--- | :--- |
| Batterij Laadstatus (SoC) | Battery State of Charge | `batSoc` | Battery 1502… | `sensor.hyxi_11902254700042_batsoc` |
| Batterijvermogen | Battery Power | `pbat` | Battery 1502… | `sensor.hyxi_11902254700042_pbat` |
| Batterijvermogen (Raw) | Battery Power (Raw) | `batP` | Battery 1502… | `sensor.hyxi_11902254700042_batp` |
| Batterij Opladen | Battery Charging | `bat_charging` | Battery 1502… | `sensor.hyxi_11902254700042_bat_charging` |
| Batterij Ontladen | Battery Discharging | `bat_discharging` | Battery 1502… | `sensor.hyxi_11902254700042_bat_discharging` |
| Netvermogen | On-grid Power | `gridP` | HYXI Hybrid Inverter | `sensor.hyxi_11902254700042_gridp` |
| Net Import | Grid Import | `grid_import` | HYXI Hybrid Inverter | `sensor.hyxi_11902254700042_grid_import` |
| Net Teruglevering | Grid Export | `grid_export` | HYXI Hybrid Inverter | `sensor.hyxi_11902254700042_grid_export` |
| Huisverbruik | Home Load | `home_load` | HYXI Hybrid Inverter | `sensor.hyxi_11902254700042_home_load` |
| Off-grid vermogen | Off-grid Power | `offGridP` | HYXI Hybrid Inverter | `sensor.hyxi_11902254700042_offgridp` |
| Energiebeheer (schakelaar) | Energy Manager | `em_enabled` | Energy Manager | – |
| EM-status | EM Status | `em_status` | Energy Manager | – |
| Apparaatcontrole en -bescherming inschakelen (optie, tandwiel bij *HYXI Modbus*) | Enable Device Control & Protection | `enable_battery_control` | – | – |

De namen komen uit de vertaalbestanden van de HYXI-integratie (`nl.json` en
`en.json`). De entity-ids volgen uit de code (`sensor.hyxi_<serienummer>_<sleutel>`),
bevestigd door `…_home_load`. De apparaten van de laatste drie regels en de
entity-ids van de schakelaars heb ik niet nagekeken.

## Stap Batterij

| Veld in de planner | Sensornaam / waarde | Apparaat | Subapparaat van | Eenheid | Entity-id |
| :--- | :--- | :--- | :--- | :--- | :--- |
| HYXI-omvormer | (het apparaat) | **HYXI Hybrid Inverter** | – | – | – |
| Laadtoestand (SOC) | **Batterij Laadstatus (SoC)** | Battery 15023254200092 | HYXI Hybrid Inverter | % | `sensor.hyxi_11902254700042_batsoc` (uit de code) |
| Bruikbare capaciteit | **20000** | – | – | Wh | – |
| Maximaal laadvermogen | Wat de batterij mag laden (datablad) | – | – | W | – |
| Maximaal ontlaadvermogen | Idem, ontladen. De omvormer kan 12 kW. | – | – | W | – |
| Minimale / maximale laadtoestand | Bijvoorbeeld 10 en 100 | – | – | % | – |

Over Modbus leest de HYXI-integratie de capaciteit niet uit, daarom vul je die zelf in.
De HYXI-omvormer en de SOC worden meestal vanzelf ingevuld.

## Stap Sensoren

| Veld in de planner | Sensornaam | Apparaat | Subapparaat van | Eenheid | Entity-id |
| :--- | :--- | :--- | :--- | :--- | :--- |
| Netvermogen (P1) | **Netvermogen** | **Slimmelezer** | – | W | `sensor.energy_grid_slimmelezer_power_consumed_slimmelezer_power_produced_net_power` (bevestigd) |
| Huisverbruik | **Huisverbruik netto AC power** (jouw template-helper) | HYXI Hybrid Inverter | – | W | `sensor.garage_hyxi_hybrid_inverter_huisverbruik_netto_ac_power` (bevestigd) |
| Zonneprognose | **Solcast Solar** (staat in je Energie-dashboard) | – | – | – | – |
| Batterijvermogen | **Batterijvermogen** | Battery 15023254200092 | HYXI Hybrid Inverter | W | `sensor.hyxi_11902254700042_pbat` (uit de code) |
| Teken batterijvermogen | **+ is ontladen** | – | – | – | – |

Toelichting per regel:

- **Netvermogen**: er zijn twee sensoren met deze naam. Kies die van de
  **Slimmelezer**, de P1-meter waarop Frank afrekent. Afname is positief
  (je grafiek: 's nachts +1,5 kW, overdag negatief bij teruglevering). Zet
  daarom **Netvermogen omdraaien uit**. Kies je toch **Netvermogen** van de
  HYXI Hybrid Inverter (`sensor.hyxi_11902254700042_gridp`, W, meet bij jou
  hetzelfde), dan moet omdraaien **aan**: daar is teruglevering positief.
- **Huisverbruik**: je helper *Huisverbruik netto AC power* telt HYXI
  Huisverbruik en SolarEdge AC Power op. Dat is het echte verbruik van het huis,
  precies wat de planner nodig heeft (het woord "netto" in de naam klopt dus
  niet helemaal, maar dat maakt niet uit). Kies **niet** Huisverbruik
  (`sensor.hyxi_11902254700042_home_load`) of Off-grid vermogen van de HYXI
  zelf: die meten de backup-uitgang, en daar zit ook de SolarEdge op. Overdag
  zijn ze dus *huis min zon*.
- **Zonneprognose**: dit is geen sensor maar de integratie die in het
  Energie-dashboard bij je zonnepanelen als prognose staat. Bij jou is dat
  Solcast Solar. De wizard vult hem daar vandaan voor in.
- **Batterijvermogen**: precies deze naam, zonder toevoeging. Hij wordt
  positief en negatief. **Niet** "Batterijvermogen (Raw)", en niet
  "Batterij Opladen" of "Batterij Ontladen" (die zijn altijd positief).
  Het teken heb jij gecontroleerd: positief als de batterij het huis voedt.

### Template-sensor voor echt huisverbruik

Deze heb je al (*Huisverbruik netto AC power*, zelfde formule). Ter referentie:
maak een template-sensor via **Instellingen → Apparaten en diensten → Helpers →
Helper aanmaken → Template → Sensor**:

```jinja
{{ states('sensor.hyxi_11902254700042_home_load') | float(0)
   + states('sensor.solaredge_i1_ac_power') | float(0) }}
```

| In de template | Sensornaam | Apparaat | Subapparaat van | Eenheid | Entity-id |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `hyxi_11902254700042_home_load` | **Huisverbruik** | HYXI Hybrid Inverter | – | W | `sensor.hyxi_11902254700042_home_load` (bevestigd) |
| `solaredge_i1_ac_power` | **AC Power** | Solaredge I1 | – | W | `sensor.solaredge_i1_ac_power` (bevestigd) |

- Kies bij de SolarEdge **AC Power**, niet "AC Power A/B/C" (per fase) of
  "AC Power Factor".
- Eenheid **W**, apparaatklasse **Vermogen**, toestandsklasse **Meting**.

Controle: 's nachts (SolarEdge op 0) is de sensor gelijk aan Huisverbruik van de
HYXI en positief. Overdag is hij hoger dan dat. De planner leert je verbruik
uit de geschiedenis van deze sensor. Geef hem dus een paar dagen.

## Stap Zonnepanelen afknijpen

| Veld in de planner | Sensornaam / waarde | Apparaat | Subapparaat van | Eenheid | Entity-id |
| :--- | :--- | :--- | :--- | :--- | :--- |
| Begrenzing PV-omvormer | **Active Power Limit** (een *number*) | **Solaredge I1** | – | % (0–100) | `number.solaredge_i1_active_power_limit` (door jou bevestigd) |
| Vermogen PV-omvormer | **AC Power** | Solaredge I1 | – | W | `sensor.solaredge_i1_ac_power` (bevestigd) |
| Maximaal vermogen PV-omvormer | **10000** | – | – | W | – |

Let op, er zijn drie entiteiten die "Active Power Limit" heten:

- het **number** op Solaredge I1, in %: **deze kiezen**;
- een **sensor** op Solaredge I1, in %: alleen uitlezen, niet kiezen;
- een **number** op het subapparaat **Enhanced Dynamic Power Control**, in W:
  niet kiezen.

Vermogen PV-omvormer is optioneel. Hiermee regelt de begrenzer sneller.

## Stap Stroomprijzen

Per richting geldt: **prijs = (sensorprijs + opslag + energiebelasting) × (1 + btw)**.
Leeg laten is 0.

**Afname**

| Veld in de planner | Kies / vul in | Apparaat | Eenheid | Entity-id |
| :--- | :--- | :--- | :--- | :--- |
| Afname: prijssensor | **Huidige consumentenprijs** | Energy Price Forecast EU NL | EUR/kWh | `sensor.huis_ooms_energy_price_forecast_eu_nl_huidige_consumentenprijs` (bevestigd) |
| Afname: opslag | **leeg** | – | €/kWh | – |
| Afname: energiebelasting | **leeg** | – | €/kWh | – |
| Afname: btw | **leeg** | – | % | – |

De consumentenprijs is al all-in (opslag, belasting en btw zitten erin), dus de
drie velden blijven leeg.

**Of: exact volgens je Frank-contract** (tarieven 2026 uit de bevestigingsbrief,
bedragen excl. btw; zie de README, *Voorbeeld: Frank Energie*):

| Veld in de planner | Kies / vul in |
| :--- | :--- |
| Afname: prijssensor | **Prijsreeks** (`sensor.huis_ooms_energy_price_forecast_eu_nl_prijsreeks`) |
| Afname: opslag | **0,015** (inkoopvergoeding 0,01815 incl. btw) |
| Afname: energiebelasting | **0,09161** (0,11085 incl. btw; verandert per 1 januari) |
| Afname: btw | **21** |

**Teruglevering**

| Veld in de planner | Kies / vul in | Apparaat | Eenheid | Entity-id |
| :--- | :--- | :--- | :--- | :--- |
| Teruglevering: prijssensor | **Prijsreeks** (de kale beursprijs) | Energy Price Forecast EU NL | EUR/kWh | `sensor.huis_ooms_energy_price_forecast_eu_nl_prijsreeks` (bevestigd) |
| Teruglevering: opslag of vergoeding | **0,01815** (Frank: inkoopvergoeding teruglevering, komt **erbij**) | – | €/kWh | – |
| Teruglevering: energiebelasting | **leeg** | – | €/kWh | – |
| Teruglevering: btw | **leeg** (aanname: geen btw terug over teruglevering) | – | % | – |

- **Laat de terugleversensor niet leeg** zolang je een all-in sensor voor afname
  gebruikt. Leeg betekent: dezelfde sensor als afname. Dan rekent de planner met
  de all-in prijs als terugleverprijs, en die is te hoog.
- *Prijsreeks* is volgens de documentatie van Energy Price Forecast EU de
  day-ahead- of spotprijs. De entity-id is bevestigd met je schermafdruk van 23-12.
- Wat Frank vanaf 2027 voor teruglevering betaalt (welke opslag of kosten, en of
  er btw over gaat) staat in je contract. Dat weet ik niet zeker. Komt Frank
  later met een eigen terugleverprijssensor, dan kies je die hier.

**Voor beide**

| Veld in de planner | Kies |
| :--- | :--- |
| Eenheid van de afnamesensor | **Automatisch** |
| Prijs per | **Kwartier** of **Uur**, wat in je Frank-contract staat |

De planner leest de echte prijzen eerst en daarna de voorspelling (48 uur).

**Prijsvoorspelling (optioneel)**

| Veld in de planner | Kies | Apparaat | Eenheid | Entity-id |
| :--- | :--- | :--- | :--- | :--- |
| Prijsvoorspelling: sensor met kale marktprijzen | **Prijsreeks** | Energy Price Forecast EU NL | EUR/kWh | `sensor.huis_ooms_energy_price_forecast_eu_nl_prijsreeks` (bevestigd) |

Vult kwartieren binnen de horizon aan waarvoor de afnamesensor nog geen prijs
heeft. De omrekening naar je afnameprijs leidt de planner zelf af; zie de README.

**Alternatief voor de afnamesensor:** *Huidige elektriciteitsprijs (All-in)* van
de Frank Energie-integratie is de echte Frank-prijs (met de prijzen per kwartier
als attribuut `prices`); de consumentenprijs van Energy Price Forecast is een
schatting. De entity-id daarvan weet ik niet; kies hem in de lijst.

## Geavanceerd

| Instelling | Waarde voor deze opstelling |
| :--- | :--- |
| Netvermogen omdraaien | **Uit** met Netvermogen van de Slimmelezer. **Aan** als je Netvermogen van de HYXI kiest. |
| Eigen verbruik | **De omvormer** (standaard). De HYXI volgt het huis dan zelf, per seconde. |
| Minimaal huisverbruik | **300 W** (standaard). Je verbruik zakt nooit onder 400 W. |

## Wat de wizard uit het Energie-dashboard haalt

Alleen bij de eerste installatie, en alleen als voorstel:

- **Netvermogen**: de vermogenssensor die bij *Elektriciteitsnet* staat;
- **Zonneprognose**: de prognose bij je zonnepanelen;
- **Laadtoestand (SOC)**: alleen als de wizard de SOC van de HYXI niet zelf vindt.

Controleer die voorstellen met de tabellen hierboven.

## Bronnen

- **HYXI-integratie** (Veldkornet, main van 16-12-2026) en hyxi-cloud-api 1.5.6:
  - de namen komen uit de Nederlandse vertaling van de integratie;
  - de eenheden en het apparaat Battery (subapparaat van de omvormer) komen uit de code.
  - **Netvermogen** (`gridP`) is Modbus-register 316, de netkant van de omvormer.
    Teruglevering is positief; een schermafdruk van 20-12-2026 bevestigt dat
    (Netvermogen 39 W en Net Teruglevering 39 W).
  - **Huisverbruik** (`home_load`) is de som van de fasevermogens van de
    backup-uitgang. Volgens de eigen documentatie van de integratie is dat bij
    een PV-omvormer op de backup-poort *huis min PV*.
  - **Batterijvermogen** (`pbat`): het teken over Modbus is door de integratie
    zelf nog niet bevestigd. Marcel heeft het op zijn installatie gecontroleerd.
- **SolarEdge Modbus Multi** (1-12-2026):
  - de apparaatnaam is "Solaredge I1" en de entiteitnamen staan in de code;
  - *Active Power Limit* (number, %) wordt als dynamisch instelpunt geschreven.
- **Energy Price Forecast EU**: het apparaat heet "Energy Price Forecast EU"
  plus de markt; de sensor heet "Huidige consumentenprijs". De eenheid geeft de
  dienst zelf door.
- **SlimmeLezer**: de sensor Netvermogen (W, afname positief) volgt uit Marcels
  geschiedenisgrafiek. Aan de entity-id te zien maakt Home Assistant hem zelf
  uit Power Consumed min Power Produced (via de netinstellingen van het
  Energie-dashboard). Dat is een afleiding uit de naam, niet nagekeken. De standaardconfiguratie van de SlimmeLezer heeft hem
  niet; die geeft alleen "Power Consumed" en "Power Produced" (kW, allebei
  positief).
