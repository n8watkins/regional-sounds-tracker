"""Countries where Apple Music publishes a chart, by two-letter code."""

_LIST = """
AE United Arab Emirates|AG Antigua and Barbuda|AI Anguilla|AM Armenia|AO Angola|AR Argentina|AT Austria|AU Australia
AZ Azerbaijan|BA Bosnia and Herzegovina|BB Barbados|BE Belgium|BG Bulgaria|BH Bahrain|BJ Benin|BM Bermuda|BO Bolivia
BR Brazil|BS Bahamas|BT Bhutan|BW Botswana|BY Belarus|BZ Belize|CA Canada|CD DR Congo|CG Republic of the Congo
CH Switzerland|CI Ivory Coast|CL Chile|CM Cameroon|CO Colombia|CR Costa Rica|CV Cape Verde|CY Cyprus|CZ Czechia
DE Germany|DK Denmark|DM Dominica|DO Dominican Republic|DZ Algeria|EC Ecuador|EE Estonia|EG Egypt|ES Spain|FI Finland
FJ Fiji|FR France|GA Gabon|GB United Kingdom|GD Grenada|GE Georgia|GH Ghana|GM Gambia|GR Greece|GT Guatemala
GW Guinea-Bissau|GY Guyana|HK Hong Kong|HN Honduras|HR Croatia|HU Hungary|ID Indonesia|IE Ireland|IL Israel|IN India
IQ Iraq|IS Iceland|IT Italy|JM Jamaica|JO Jordan|JP Japan|KE Kenya|KG Kyrgyzstan|KH Cambodia|KN St Kitts and Nevis
KR South Korea|KW Kuwait|KY Cayman Islands|KZ Kazakhstan|LA Laos|LB Lebanon|LC St Lucia|LK Sri Lanka|LR Liberia
LT Lithuania|LU Luxembourg|LV Latvia|LY Libya|MA Morocco|MD Moldova|ME Montenegro|MG Madagascar|MK North Macedonia
ML Mali|MM Myanmar|MN Mongolia|MO Macao|MR Mauritania|MS Montserrat|MT Malta|MU Mauritius|MV Maldives|MW Malawi
MX Mexico|MY Malaysia|MZ Mozambique|NA Namibia|NE Niger|NG Nigeria|NI Nicaragua|NL Netherlands|NO Norway|NP Nepal
NZ New Zealand|OM Oman|PA Panama|PE Peru|PG Papua New Guinea|PH Philippines|PL Poland|PT Portugal|PY Paraguay|QA Qatar
RO Romania|RS Serbia|RU Russia|RW Rwanda|SA Saudi Arabia|SB Solomon Islands|SC Seychelles|SE Sweden|SG Singapore
SI Slovenia|SK Slovakia|SL Sierra Leone|SN Senegal|SR Suriname|SV El Salvador|SZ Eswatini|TC Turks and Caicos|TD Chad
TH Thailand|TJ Tajikistan|TM Turkmenistan|TN Tunisia|TO Tonga|TR Turkey|TT Trinidad and Tobago|TW Taiwan|TZ Tanzania
UA Ukraine|UG Uganda|US United States|UY Uruguay|UZ Uzbekistan|VC St Vincent and the Grenadines|VE Venezuela
VG British Virgin Islands|VN Vietnam|VU Vanuatu|XK Kosovo|YE Yemen|ZA South Africa|ZM Zambia|ZW Zimbabwe
"""

NAMES = {entry[:2]: entry[3:] for line in _LIST.strip().splitlines() for entry in line.split("|")}

# Homes of a sound that Apple serves with another country's chart, or not at all.
NAMES_WITHOUT_CHART = {"CU": "Cuba", "GP": "Guadeloupe", "GF": "French Guiana", "HT": "Haiti", "MQ": "Martinique", "PR": "Puerto Rico", "RE": "Réunion"}


def name(code):
    return NAMES.get(code) or NAMES_WITHOUT_CHART.get(code) or code
