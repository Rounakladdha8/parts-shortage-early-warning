"""Fixed settings for the SIMULATED battery pack assembly line.

Everything here is invented. Supplier names are fictional and use the
reserved `.example` email domain, so they cannot point at a real company.
"""
from datetime import date

# ---- Time -----------------------------------------------------------------
START_DATE = date(2026, 1, 5)   # day 0 (a Monday)
N_DAYS = 180                    # days of recorded data: day 0 .. day 179
WARMUP_DAYS = 60                # simulated before day 0 so the order pipeline is "lived in"

# ---- Seeds ----------------------------------------------------------------
DEV_SEED = 42                               # main dataset (data/raw), used for building
DEV_SEEDS = [42, 43, 44, 45, 46]            # ALL building and tuning happens on these five
EVAL_SEEDS = list(range(1001, 1021))        # 20 held-out runs: untouched until the final Phase 5 test

# ---- Line -----------------------------------------------------------------
SHIFTS = ["A", "B"]
BASE_DAILY_PLAN = 120           # packs per working day (60 per shift)
SHIFT_MINUTES = 480
WORKDAYS = {0, 1, 2, 3, 4, 5}   # Monday..Saturday (Sunday off)
BASE_SCRAP_RATE = 0.015         # share of started packs scrapped at end-of-line test

# ---- Plant's own ordering rule (what the plant's planning system does) ------
MRP_USAGE_WINDOW = 14           # trailing days used to estimate daily usage
ORDER_COVER_DAYS = 14           # each order tops the position up by ~14 days of usage
COUNT_CYCLE_DAYS = 14           # every part is cycle-counted about every 14 days

# ---- Suppliers ------------------------------------------------------------
# stated_on_time = the scorecard value the plant has on file (goes into raw data)
# true_on_time   = how the supplier really behaves in the simulation (answers only)
SUPPLIERS = [
    # id,   name,                           region,          stated, true,  email domain
    ("S01", "Kestrel Cell Works",           "Asia",          0.88, 0.87, "kestrelcell.example"),
    ("S02", "Northbay Circuit Co.",         "Asia",          0.92, 0.91, "northbaycircuit.example"),
    ("S03", "Ridgeway Metalform",           "North America", 0.95, 0.95, "ridgewaymetal.example"),
    ("S04", "Velmora Thermal",              "Europe",        0.85, 0.86, "velmora.example"),
    ("S05", "Quillon Enclosures",           "North America", 0.93, 0.92, "quillon.example"),
    ("S06", "Tidepool Materials",           "Asia",          0.80, 0.72, "tidepoolmat.example"),
    ("S07", "Harrow Lane Wiring",           "North America", 0.96, 0.96, "harrowlane.example"),
    ("S08", "Brightfjord Power Components", "Europe",        0.82, 0.75, "brightfjord.example"),
]

# ---- Parts (bill of materials for one pack) --------------------------------
# ss_days = safety stock expressed in days of normal usage
# aliases = other names people use for the part in emails, notes and typed fields
PARTS = [
    # id,    name,                      supplier, cost,  qty, lead, ss_days, multiple, single, aliases
    ("P001", "Cell Module 24S",          "S01", 410.00,  4, 28, 4,   48, True,  ["cell module", "CELL MOD 24S", "cell modules", "Cell Mod"]),
    ("P002", "BMS Master Board",         "S02", 185.00,  1, 21, 4,   50, True,  ["BMS master", "master BMS board", "BMS-MASTER"]),
    ("P003", "BMS Slave Board",          "S02",  62.00,  4, 21, 4,  200, True,  ["BMS slave", "slave boards", "BMS-SLAVE"]),
    ("P004", "Copper Busbar 150mm",      "S03",   3.40, 12, 10, 3, 1000, False, ["busbar 150", "Busbar Cu 150", "BUSBAR-150"]),
    ("P005", "Copper Busbar 300mm",      "S03",   5.10,  6, 10, 3,  500, False, ["busbar 300", "Busbar Cu 300", "BUSBAR-300"]),
    ("P006", "Aluminium Cooling Plate",  "S04",  48.00,  2, 18, 5,   60, True,  ["cooling plate", "cooling plates", "Cool Plate Al"]),
    ("P007", "Enclosure Lower Tray",     "S05", 120.00,  1, 12, 4,   20, True,  ["lower tray", "tray", "ENCL TRAY"]),
    ("P008", "Enclosure Lid",            "S05",  75.00,  1, 12, 4,   20, True,  ["lid", "pack lid", "ENCL LID"]),
    ("P009", "Thermal Interface Pad",    "S06",   2.20,  8, 24, 5, 1000, False, ["thermal pad", "TIM pad", "thermal pads"]),
    ("P010", "HV Wire Harness",          "S07",  58.00,  1,  9, 3,   50, False, ["HV harness", "high voltage harness", "HV-HARN"]),
    ("P011", "LV Sense Harness",         "S07",  21.00,  2,  9, 3,  100, False, ["LV harness", "sense harness", "LV-HARN"]),
    ("P012", "Main Contactor 400V",      "S08",  39.00,  2, 30, 5,  100, True,  ["contactor", "contactors", "main contactors"]),
    ("P013", "Pyro Fuse 400A",           "S08",  27.00,  1, 30, 5,  100, True,  ["pyro fuse", "pyrofuse", "fuse 400A"]),
    ("P014", "Coolant Hose Assembly",    "S04",   9.50,  2, 18, 4,  100, False, ["coolant hose", "hoses", "coolant hoses"]),
    ("P015", "Pack Gasket",              "S06",   6.80,  1, 24, 4,  100, False, ["gasket", "gaskets", "pack seal"]),
    ("P016", "M6 Flange Bolt",           "S03",   0.12, 40,  7, 3, 5000, False, ["M6 bolts", "flange bolts", "bolts M6"]),
    ("P017", "Current Sensor",           "S02",  33.00,  1, 21, 4,   50, True,  ["current sensor", "shunt sensor", "CUR-SENS"]),
    ("P018", "Vent Valve",               "S06",   4.10,  1, 24, 4,  100, False, ["vent valve", "vents", "pressure vent"]),
    ("P019", "HV Connector",             "S07",  16.00,  2,  9, 3,  100, False, ["HV connector", "HV connectors", "HV plug"]),
    ("P020", "Label Kit",                "S03",   0.90,  1,  7, 3,  500, False, ["labels", "label kit", "label kits"]),
]

PART_IDS = [p[0] for p in PARTS]
PART = {p[0]: dict(name=p[1], supplier_id=p[2], unit_cost=p[3], qty=p[4], lead=p[5],
                   ss_days=p[6], multiple=p[7], single=p[8], aliases=p[9]) for p in PARTS}
SUPPLIER = {s[0]: dict(name=s[1], region=s[2], stated=s[3], true=s[4], domain=s[5]) for s in SUPPLIERS}


def daily_usage(part_id: str) -> int:
    """Units of a part used on a normal production day."""
    return BASE_DAILY_PLAN * PART[part_id]["qty"]


def safety_stock(part_id: str) -> int:
    """Safety stock in units, rounded up to the nearest 10."""
    raw = PART[part_id]["ss_days"] * daily_usage(part_id)
    return int(-(-raw // 10) * 10)


EQUIPMENT_REASONS = ["Conveyor jam", "Weld cell fault", "EOL tester down",
                     "Robot gripper fault", "Torque tool calibration"]
CARRIERS = ["FastFreight Lines", "BlueRiver Logistics", "OceanSpan Cargo", "AirLift Express"]
SUPERVISORS = ["R. Okafor", "J. Lindqvist", "M. Haddad", "T. Nguyen"]
DELAY_CAUSES = ["port congestion", "a raw material shortage", "a quality hold at our plant",
                "customs clearance", "a machine breakdown", "carrier capacity problems"]
