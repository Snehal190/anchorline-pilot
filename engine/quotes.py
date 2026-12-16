"""One investing quote a day (India date), the same on the dashboard and in the evening report."""
from datetime import datetime

from .util import IST

QUOTES = [
    ("The stock market is a device for transferring money from the impatient to the patient.", "Warren Buffett"),
    ("Risk comes from not knowing what you're doing.", "Warren Buffett"),
    ("Know what you own, and know why you own it.", "Peter Lynch"),
    ("The four most dangerous words in investing are: this time it's different.", "Sir John Templeton"),
    ("The investor's chief problem, and even his worst enemy, is likely to be himself.", "Benjamin Graham"),
    ("Price is what you pay. Value is what you get.", "Warren Buffett"),
    ("In investing, what is comfortable is rarely profitable.", "Robert Arnott"),
    ("Behind every stock is a company. Find out what it's doing.", "Peter Lynch"),
    ("Bull markets are born on pessimism, grow on skepticism, mature on optimism, and die on euphoria.", "Sir John Templeton"),
    ("The most important quality for an investor is temperament, not intellect.", "Warren Buffett"),
    ("Rule No. 1: Never lose money. Rule No. 2: Never forget rule No. 1.", "Warren Buffett"),
    ("The individual investor should act consistently as an investor and not as a speculator.", "Benjamin Graham"),
    ("Markets can remain irrational longer than you can remain solvent.", "attributed to John Maynard Keynes"),
    ("It's not whether you're right or wrong, but how much you make when right and lose when wrong.", "George Soros"),
]


def today():
    d = datetime.now(IST).date()
    text, who = QUOTES[d.toordinal() % len(QUOTES)]
    return {"text": text, "by": who, "date": d.isoformat()}
