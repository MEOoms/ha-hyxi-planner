# Welke sensor waar? (opstelling Marcel)

Een spiekbriefje bij de wizard en bij **Configureren** van de HYXI Energieplanner.
Het geldt voor deze opstelling: net op de grid-poort van de HYXI all-in-one, en
het huis en de SolarEdge samen op de backup-uitgang. De HYXI wordt lokaal uitgelezen
via Modbus met de HYXI-integratie (Veldkornet, v1.7.x). De SolarEdge loopt via
SolarEdge Modbus Multi.

De vetgedrukte namen zijn de **weergavenamen** die de HYXI-integratie zelf geeft
(Nederlands). De entity-id (`sensor.…`) staat er bij de HYXI-sensoren niet bij,
omdat die per installatie verschilt (hij bevat onder meer de apparaatnaam en kan
door jezelf zijn aangepast). Zo vind je hem:

1. Ga naar **Instellingen → Apparaten en diensten → Apparaten** en open het
   apparaat uit de kolom *Apparaat* (bijvoorbeeld **Battery 1502…**).
2. Klik bij *Sensoren* op de sensor met de vetgedrukte naam.
3. Klik op het tandwiel. Het veld **Entiteit-ID** is de naam die je zoekt.

In de wizard hoef je de id niet te typen: begin in het keuzeveld de weergavenaam
te typen en kies de regel waaronder het juiste apparaat staat.

## HYXI-apparaten

De HYXI-integratie maakt vier apparaten aan:

| Apparaat | Wat erop staat | Nodig voor de planner? |
| :--- | :--- | :--- |
| **Battery 1502…** | Alles van het batterijpakket: laadtoestand, batterijvermogen, spanning, temperatuur | Ja: SOC en batterijvermogen |
| **HYXI Hybrid Inverter** | Net (grid-poort), backup-uitgang (huis), PV-ingangen van de HYXI zelf | Ja: het apparaat zelf en het netvermogen |
| **Energy Manager** | De eigen energiemanager van de HYXI-integratie | Nee. **Moet uit staan**, anders weigert de HYXI de commando's van de planner |
| **HYXI Modbus Service** | De Modbus-verbinding | Nee |

## Stap Batterij

| Veld in de planner | Kies / vul in | Apparaat | Toelichting |
| :--- | :--- | :--- | :--- |
| HYXI-omvormer | **HYXI Hybrid Inverter** | – | Het apparaat dat de commando's krijgt. Wordt meestal vanzelf ingevuld. |
| Laadtoestand (SOC) | **Batterij Laadstatus (SoC)** | Battery | In %. Wordt meestal vanzelf ingevuld. |
| Bruikbare capaciteit | **20000 Wh** | – | Over Modbus leest de HYXI-integratie de capaciteit niet uit. |
| Maximaal laadvermogen | Wat de batterij mag laden | – | De omvormer kan 12 kW. Wat het batterijpakket zelf toelaat, staat in het datablad. |
| Maximaal ontlaadvermogen | Idem, ontladen | – | Idem. |
| Minimale / maximale laadtoestand | Bijvoorbeeld 10 % en 100 % | – | De grenzen waarbinnen de planner blijft. |

## Stap Sensoren

| Veld in de planner | Kies | Apparaat | Toelichting |
| :--- | :--- | :--- | :--- |
| Netvermogen (P1) | **Netvermogen** | Slimmelezer (Meterkast) | Let op: de HYXI Hybrid Inverter heeft ook een sensor "Netvermogen". Kies die van het apparaat **Slimmelezer**. Dat is de P1-meter waarop Frank afrekent. Hij is in W en afname is positief ('s nachts zo'n 1,5 kW, overdag bij teruglevering negatief). **Netvermogen omdraaien** moet daarom **uit**. Kies je toch de HYXI-sensor, dan moet omdraaien **aan**: daar is teruglevering positief. |
| Huisverbruik | **Een eigen template-sensor** (zie hieronder) | – | Niet "Huisverbruik" of "Off-grid vermogen" van de HYXI: die meten de backup-uitgang, en daar zit ook de SolarEdge op. Overdag zijn ze dus *huis min zon*. |
| Zonneprognose | Je zonneprognose uit het Energie-dashboard | – | Bijvoorbeeld Forecast.Solar of Solcast. |
| Batterijvermogen | De sensor met weergavenaam **Batterijvermogen** (precies zo, zonder toevoeging) | Battery 1502… | In W, wordt positief en negatief. Dus **niet** "Batterijvermogen (Raw)", en niet "Batterij Opladen" of "Batterij Ontladen": die laatste twee zijn altijd positief. De entity-id zoek je op zoals hierboven beschreven. |
| Teken batterijvermogen | **+ is ontladen** | – | Gecontroleerd door Marcel: positief als de batterij het huis voedt. |

### Template-sensor voor het netvermogen (SlimmeLezer)

Alleen nodig als je SlimmeLezer **geen** sensor Netvermogen heeft, maar alleen
Power Consumed en Power Produced (de standaard-ESPHome-configuratie). Maak dan een
template-sensor via **Instellingen → Apparaten en diensten → Helpers →
Helper aanmaken → Template → Sensor**:

```jinja
{% set af = 'sensor.VERVANG_power_consumed' %}
{% set terug = 'sensor.VERVANG_power_produced' %}
{% if has_value(af) and has_value(terug) %}
  {{ ((states(af) | float - states(terug) | float) * 1000) | round(0) }}
{% else %}
  {{ none }}
{% endif %}
```

- `VERVANG_power_consumed`: **Power Consumed** van het apparaat SlimmeLezer
  (waarschijnlijk `sensor.slimmelezer_power_consumed`).
- `VERVANG_power_produced`: **Power Produced** van het apparaat SlimmeLezer
  (waarschijnlijk `sensor.slimmelezer_power_produced`).
- Eenheid **W**, apparaatklasse **Vermogen**, toestandsklasse **Meting**.
- Is de SlimmeLezer even weg, dan wordt de sensor *onbekend* in plaats van 0.

Controle: als je stroom afneemt is de sensor positief, bij teruglevering negatief.

### Template-sensor voor echt huisverbruik

Maak een template-sensor via **Instellingen → Apparaten en diensten → Helpers →
Helper aanmaken → Template → Sensor**:

```jinja
{{ states('sensor.VERVANG_hyxi_huisverbruik') | float(0)
   + states('sensor.VERVANG_solaredge_ac_power') | float(0) }}
```

- `VERVANG_hyxi_huisverbruik`: **Huisverbruik** van de HYXI Hybrid Inverter
  (de backup-uitgang).
- `VERVANG_solaredge_ac_power`: **AC Power** van de SolarEdge (SolarEdge Modbus
  Multi, waarschijnlijk `sensor.solaredge_i1_ac_power`).
- Eenheid **W**, apparaatklasse **Vermogen**, toestandsklasse **Meting**.

Controle: 's nachts (SolarEdge op 0) is de sensor gelijk aan Huisverbruik van de
HYXI en positief. Overdag is hij hoger dan dat. De planner leert je verbruik
uit de geschiedenis van deze sensor. Geef hem dus een paar dagen.

## Stap Zonnepanelen afknijpen

| Veld in de planner | Kies / vul in | Apparaat | Toelichting |
| :--- | :--- | :--- | :--- |
| Begrenzing PV-omvormer | **`number.solaredge_i1_active_power_limit`** | SolarEdge | Het **number**, niet de sensor met dezelfde naam. 0–100 %. |
| Vermogen PV-omvormer | **AC Power** (`sensor.solaredge_i1_ac_power`, waarschijnlijk) | SolarEdge | Optioneel. Hiermee regelt de begrenzer sneller. |
| Maximaal vermogen PV-omvormer | **10000 W** | – | Het vermogen dat bij 100 % hoort. |

## Stap Stroomprijzen

| Veld in de planner | Kies / vul in | Toelichting |
| :--- | :--- | :--- |
| Prijssensor | **`sensor.huis_ooms_energy_price_forecast_eu_nl_huidige_consumentenprijs`** | Energy Price Forecast EU. Leest echte prijzen eerst, daarna de voorspelling (48 uur). |
| Soort prijs in de sensor | **All-in** | Deze sensor geeft de consumentenprijs, inclusief belasting en btw. |
| Eenheid | **Automatisch** | De sensor meldt zelf EUR/kWh. |
| Prijs per | **Kwartier** of **Uur** | Wat in je Frank-contract staat. |
| Opslag leverancier, energiebelasting, btw | Uit je contract | Bij een all-in prijs gebruikt de planner deze alleen om de kale prijs terug te rekenen voor de terugleverprijs. |
| Prijssensor teruglevering | Leeg laten | Frank heeft er nog geen. |
| Terugleveren: deel van de kale prijs / vaste vergoeding | Uit je contract | Teruglevering = deel × kale prijs + vaste vergoeding (mag negatief, als kosten). |

## Geavanceerd

| Instelling | Waarde voor deze opstelling |
| :--- | :--- |
| Netvermogen omdraaien | **Aan** als je **Netvermogen** van de HYXI gebruikt (zie boven). Uit bij een P1-meter waarbij afname positief is. |
| Eigen verbruik | **De omvormer** (standaard). De HYXI volgt het huis dan zelf, per seconde. |

## Bronnen

Nagekeken in de code van de HYXI-integratie (Veldkornet, main van 16-12-2026) en
hyxi-cloud-api 1.5.6:

- **Netvermogen** (`gridP`): de integratie rekent *Net Teruglevering* als de
  positieve kant. Een schermafdruk van 20-12-2026 bevestigt dat: Netvermogen 39 W
  en Net Teruglevering 39 W.
- **Huisverbruik** (`home_load`) is de som van de fasevermogens van de
  backup-uitgang. Volgens de eigen documentatie van de integratie is dat bij een
  PV-omvormer op de backup-poort *huis min PV*.
- **Batterijvermogen** (`pbat`) en de andere batterijsensoren staan op het
  apparaat Battery. Het teken over Modbus is door de integratie zelf nog niet
  bevestigd; Marcel heeft het op zijn installatie gecontroleerd.
- SolarEdge Modbus Multi (1-12-2026): *Active Power Limit* is een number van
  0–100 % dat als dynamisch instelpunt wordt geschreven.
