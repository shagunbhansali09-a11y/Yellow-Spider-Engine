"""City -> state -> region for the cities in location_map.csv. Fixed table, no lookups.
A `state` column in location_map.csv overrides this."""
S = {
 "Delhi": "delhi noida ghaziabad gurugram faridabad sonipat bahadurgarh modinagar hapur",
 "Haryana": "rohtak panipat hisar karnal yamunanagar panchkula ambala sirsa bhiwani kurukshetra palwal bhiwadi",
 "Maharashtra": "mumbai pune nagpur nashik thane kolhapur solapur nanded amravati jalgaon sangli satara latur wardha shirdi ahmednagar yavatmal chhatrapati",
 "Karnataka": "bangalore mysore mangaluru hassan tumakuru belagavi dharwad davanagere ballari kolar shivamogga udupi gulbarga vijayapura raichur bidar",
 "Telangana": "hyderabad warangal sangareddy",
 "Andhra Pradesh": "vizag visakhapatnam vijayawada guntur tirupati nellore kakinada rajahmundry kurnool srikakulam vizianagaram",
 "Tamil Nadu": "chennai coimbatore madurai tiruchirappalli salem vellore tirupur erode kanchipuram thanjavur tirunelveli thoothukudi thiruvallur tiruvannamalai",
 "Kerala": "thiruvananthapuram kochi kozhikode thrissur",
 "West Bengal": "kolkata siliguri hooghly asansol kharagpur bardhaman",
 "Gujarat": "ahmedabad surat vadodara rajkot bhavnagar jamnagar anand nadiad bharuch navsari valsad morbi gandhidham bhuj ankleshwar",
 "Rajasthan": "jaipur jodhpur udaipur kota ajmer bikaner alwar bhilwara sikar bharatpur jhunjhunu",
 "Uttar Pradesh": "lucknow kanpur varanasi agra prayagraj meerut gorakhpur moradabad bareilly aligarh jhansi mathura vrindavan saharanpur firozabad bijnor mirzapur muzaffarnagar shahjahanpur sultanpur raebareli etawah jaunpur deoria basti azamgarh mau sambhal shamli sitapur",
 "Bihar": "patna gaya muzaffarpur bhagalpur purnia darbhanga begusarai katihar saran siwan samastipur sitamarhi sasaram",
 "Jharkhand": "ranchi jamshedpur dhanbad bokaro hazaribagh deoghar daltonganj",
 "Odisha": "bhubaneswar rourkela berhampur sambalpur puri",
 "Chhattisgarh": "raipur durg bilaspur raigarh surguja",
 "Madhya Pradesh": "bhopal indore jabalpur gwalior ujjain rewa sagar ratlam satna sehore shivpuri vidisha narmadapuram",
 "Punjab": "ludhiana amritsar jalandhar mohali patiala bathinda hoshiarpur pathankot sangrur rupnagar rajpura",
 "Chandigarh": "chandigarh",
 "Uttarakhand": "dehradun haridwar roorkee haldwani rudrapur vikasnagar",
 "Himachal Pradesh": "solan shimla kangra una sundarnagar",
 "Jammu & Kashmir": "jammu srinagar udhampur",
 "Assam": "guwahati dibrugarh nagaon jorhat silchar tezpur",
 "Goa": "goa",
 "Puducherry": "pondicherry",
}
REGION = {
 "north": "Delhi Haryana Punjab Chandigarh Uttarakhand Himachal Pradesh Jammu & Kashmir Uttar Pradesh Rajasthan",
 "south": "Karnataka Telangana Andhra Pradesh Tamil Nadu Kerala Puducherry",
 "east": "West Bengal Bihar Jharkhand Odisha",
 "west": "Maharashtra Gujarat Goa",
 "central": "Madhya Pradesh Chhattisgarh",
 "northeast": "Assam",
}
CITY_STATE = {c: st for st, cs in S.items() for c in cs.split()}
STATE_REGION = {}
for _r, _s in REGION.items():
    for _st in S:
        if _st in _s:
            STATE_REGION.setdefault(_st, _r)
STATE_REGION["Uttar Pradesh"] = "north"


def state_of(row):
    return (row.get("state") or CITY_STATE.get(row["city"].strip().lower(), "")).strip()


def region_of(row):
    return STATE_REGION.get(state_of(row), "")
