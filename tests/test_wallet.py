"""The wallet's shared rules, as the hub works them out: how a split or shared bill counts.

wallet_allocation.json is a copy of xrnwal's docs/cases/allocation.json, the case file the phone and
the laptop page run too; copy it again whenever it changes there.
"""
import calendar
import json
import os
import shutil
import tempfile
import unittest
from datetime import date, datetime

import support  # noqa: F401 - puts server/ on the path
from support import (
    BTC, BUY, CAR, CARD, CINEMA, CLOUD, DINNER, EVERYDAY, FLAT, GROCERIES, HOUSEHOLD, KIM, SAM, SETTLE, SHOP, STREAMLY, SUPER,
    SUBSCRIPTIONS, TAXI, USER, V4_NOW, VAS, WATCH, make_wallet, ms, wallet_v4,
)
from hublib import allocation, api, daybook, moneyreview, review
from hublib.log import HubLog
from hublib.sources import Sources
from hublib.wallet import WORTH_KINDS, Wallet

CASES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "wallet_allocation.json")


def lists(pairs):
    return [list(p) for p in pairs]


class SharedCases(unittest.TestCase):
    def test_every_case_in_the_shared_file(self):
        with open(CASES, encoding="utf-8") as f:
            cases = json.load(f)["cases"]
        self.assertGreaterEqual(len(cases), 10)
        for case in cases:
            with self.subTest(case["name"]):
                bill = case["bill"]
                by_category, people = allocation.allocate(
                    bill, case["parts"], case["shares"], paid_by_person=bill["accountId"] >= 100)
                self.assertEqual(lists(by_category), case["byCategory"])
                self.assertEqual(lists(people), case["people"])

    def test_the_wallet_copy_gives_each_bill_its_parts_and_shares(self):
        wallet = {
            "accounts": [{"id": 1, "kind": 0}, {"id": 101, "kind": 2}],
            "billParts": [{"billId": 7, "categoryId": 2, "amountCents": 600}, {"billId": 7, "categoryId": 3, "amountCents": 400}],
            "billShares": [{"billId": 7, "accountId": 101, "amountCents": 333}],
        }
        found = allocation.Allocator(wallet)
        bill = {"id": 7, "type": 0, "amountCents": 1000, "rate": 1, "categoryId": 2, "accountId": 1}
        self.assertEqual(found.of(bill), ([(2, 400), (3, 267)], [(101, 333)]))
        self.assertTrue(found.is_split(bill))
        paid_by_them = {"id": 8, "type": 0, "amountCents": 500, "rate": 1, "categoryId": 4, "accountId": 101}
        self.assertEqual(found.of(paid_by_them), ([(4, 500)], [(101, -500)]))
        self.assertFalse(found.is_split(paid_by_them))


class OddCopies(unittest.TestCase):
    """What a damaged or older copy gives: never an error, and the bill's whole amount where its
    split can't be trusted."""

    def bill(self, **over):
        return {"type": 0, "amountCents": 1000, "rate": 1, "categoryId": 2, "accountId": 1, **over}

    def test_parts_that_do_not_add_up_count_as_the_bills_own_category(self):
        self.assertEqual(allocation.allocate(self.bill(), [(2, 700), (3, 200)]), ([(2, 1000)], []))
        self.assertEqual(allocation.allocate(self.bill(), [(2, 1200), (3, -200)]), ([(2, 1000)], []))
        self.assertEqual(allocation.allocate(self.bill(), [(2, "700"), (3, 300)]), ([(2, 1000)], []))

    def test_a_bill_of_nothing_counts_nothing(self):
        self.assertEqual(allocation.allocate(self.bill(amountCents=0), [(2, 0), (3, 0)]), ([], []))

    def test_shares_on_an_income_or_a_bill_a_person_paid_are_left_out(self):
        self.assertEqual(allocation.allocate(self.bill(type=1), [], [(101, 300)]), ([(2, 1000)], []))
        self.assertEqual(allocation.allocate(self.bill(accountId=101), [], [(102, 300)], paid_by_person=True),
                         ([(2, 1000)], [(101, -1000)]))

    def test_an_unreadable_bill_counts_nothing(self):
        for odd in (self.bill(rate="x"), self.bill(rate=float("nan")), self.bill(amountCents="1000"), self.bill(type=True),
                    self.bill(type=2), self.bill(amountCents=None)):
            with self.subTest(odd):
                self.assertEqual(allocation.allocate(odd), ([], []))

    def test_an_uncategorised_part_sorts_first(self):
        got, _ = allocation.allocate(self.bill(categoryId=None), [(3, 500), (None, 500)], [(101, 1)])
        self.assertEqual(got, [(None, 500), (3, 499)])

    def test_a_half_rounds_away_from_zero(self):
        self.assertEqual(allocation.half_away(2.5), 3)
        self.assertEqual(allocation.half_away(-2.5), -3)
        self.assertEqual(allocation.half_away(2.4999), 2)
        self.assertEqual(allocation.allocate(self.bill(amountCents=5, rate=0.5)), ([(2, 3)], []))

    def test_no_parts_or_shares_in_an_older_copy(self):
        found = allocation.Allocator({"accounts": [{"id": 1}], "billParts": "junk"})
        self.assertEqual(found.of(self.bill(id=1)), ([(2, 1000)], []))


# ---- the sums that use the rule ----------------------------------------------------------------
# November 2026 in wallet_v4, by your own part: rent 1,800.00 (outside the budget), the supermarket's
# 100.00 split 70/30, the taxi's US$20.00 at 1.5 less Kim's US$4.00, Streamly 15.99, the dinner's 90.00
# less Sam's and Kim's 30.00 each, the cinema Sam paid 24.00, groceries 45.00.
NOV_SPENT = 180000 + 10000 + 2400 + 1599 + 3000 + 2400 + 4500
NOV_IN_BUDGET = NOV_SPENT - 180000


class Today(unittest.TestCase):
    def test_the_month_counts_only_your_own_part_by_each_parts_category(self):
        view = daybook.money_view(wallet_v4(), V4_NOW)
        self.assertEqual(view["monthCents"], NOV_SPENT)
        self.assertEqual(view["budget"]["spentCents"], NOV_IN_BUDGET)  # was 30,499: whole bills
        self.assertEqual(view["earnedCents"], 400000)
        # Household's 30.00 and the dinner's own 30.00 tie for third.
        self.assertEqual([t["cents"] for t in view["top"]], [180000, 7000 + 4500, 3000])
        self.assertEqual(view["top"][1]["name"], "Groceries")  # the supermarket's grocery part, not all of it

    def test_rollover_carries_what_your_own_part_left(self):
        w = wallet_v4()
        settings = json.loads(w["settings"])
        w["settings"] = json.dumps({**settings, "rolloverFrom": "2026-11"})
        view = daybook.money_view(w, datetime(2026, 12, 5, 9))
        self.assertEqual(view["budget"]["carriedCents"], 150000 - NOV_IN_BUDGET)
        self.assertEqual(view["budget"]["cents"], 150000 + 150000 - NOV_IN_BUDGET)


class ReviewMonths(unittest.TestCase):
    def test_this_months_categories_count_the_parts_under_their_top_category(self):
        m = review.money(wallet_v4(), V4_NOW)
        self.assertEqual(m["months"][-1]["spentCents"], NOV_IN_BUDGET)
        self.assertEqual(m["months"][-1]["outsideCents"], 180000)
        self.assertEqual({c["name"]: c["cents"] for c in m["categories"]},
                         {"Food": 7000 + 4500 + 3000, "Household": 3000, "Transport": 2400, "Fun": 2400, "Subscriptions": 1599})


class Folder(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="xrnhub-wallet-")
        self.addCleanup(shutil.rmtree, self.home)
        make_wallet(self.home, wallet_v4())

    def get(self, path, now=V4_NOW, **query):
        src = Sources(self.home, USER)
        return api.answer(path, api.Ask(src, None, USER, now, lambda name, fallback: query.get(name, fallback)))


class MoneyApi(Folder):
    def test_people_are_listed_apart_with_what_they_owe(self):
        doc = self.get("/api/v1/money")
        self.assertEqual([a["name"] for a in doc["accounts"]], ["Everyday", "Card", "Travel"])
        people = {p["name"]: p for p in doc["people"]}
        # Sam: their 30.00 of the dinner, less the 24.00 cinema they paid, less the 30.00 they paid back.
        self.assertEqual(people["Sam"]["balanceCents"], 3000 - 2400 - 3000)
        # Kim: 30.00 of the dinner and US$4.00 of the taxi, in Kim's dollars at the taxi's rate.
        self.assertEqual(people["Kim"]["balanceCents"], 3000 + 600)
        self.assertEqual(set(people["Kim"]), {"id", "name", "currency", "balanceCents", "balanceBaseCents", "inNetWorth", "archived", "note"})
        self.assertEqual(doc["owed"], {"toYouCents": 3600, "byYouCents": -2400})
        by = {a["name"]: a["balanceCents"] for a in doc["accounts"]}
        self.assertEqual(by["Card"], -(1499 + 1499 + 1599 + 1599 + 9900 + 9000))  # the whole dinner left the card
        self.assertEqual(by["Travel"], 20000 - 2000)

    def test_holdings_are_valued_at_their_latest_price_or_value(self):
        doc = self.get("/api/v1/money")
        h = {x["name"]: x for x in doc["holdings"]}
        fund = h["Index fund"]
        self.assertEqual((fund["kind"], fund["symbol"], fund["units"], fund["price"], fund["priceDay"]), ("shares", "VAS.AX", 11, 104.0, "2026-11-19"))
        self.assertEqual((fund["valueCents"], fund["valueBaseCents"], fund["costCents"], fund["gainBaseCents"]), (114400, 114400, 110100, 4300))
        coins = h["Coins"]
        self.assertEqual((coins["kind"], coins["currency"], coins["valueCents"], coins["valueBaseCents"]), ("crypto", "USD", 80000, 120000))
        self.assertEqual(coins["gainBaseCents"], 120000 - 90000)
        self.assertEqual((h["Super"]["valueCents"], h["Super"]["valuedOn"], h["Super"]["units"]), (2650000, "2026-11-15", None))
        self.assertEqual((h["Car"]["kind"], h["Car"]["valueCents"]), ("vehicle", 1100000))
        self.assertEqual((h["Flat"]["kind"], h["Watch"]["kind"], h["Watch"]["inNetWorth"]), ("property", "other", False))

    def test_net_worth_is_accounts_people_and_holdings(self):
        worth = self.get("/api/v1/money")["netWorth"]
        accounts = 1763500 - 25096 + 27000  # Everyday, Card (a debt), Travel's US$180.00
        self.assertEqual(worth["byKind"], {
            "accounts": accounts, "people": 1200, "shares": 114400, "crypto": 120000, "super": 2650000,
            "property": 50000000, "vehicle": 1100000, "other": 0})  # the watch isn't counted
        self.assertEqual(list(worth["byKind"]), list(WORTH_KINDS))
        self.assertEqual(worth["netCents"], sum(worth["byKind"].values()))
        self.assertEqual(worth["debtsCents"], -25096 - 2400)
        self.assertEqual(worth["assetsCents"], worth["netCents"] - worth["debtsCents"])

    def test_a_split_bill_lists_its_parts_and_a_shared_one_its_shares(self):
        doc = self.get("/api/v1/money/transactions", **{"from": "2026-11-01", "to": "2026-11-20"})
        self.assertEqual(doc["totals"], {"expenseCents": NOV_SPENT, "incomeCents": 400000})
        by = {t["id"]: t for t in doc["transactions"]}
        shop = by[SHOP]
        self.assertEqual((shop["category"], shop["baseCents"], shop["ownBaseCents"]), ("Groceries", 10000, 10000))
        self.assertEqual(shop["parts"], [
            {"categoryId": GROCERIES, "category": "Groceries", "parentCategory": "Food", "amountCents": 7000, "ownBaseCents": 7000},
            {"categoryId": HOUSEHOLD, "category": "Household", "parentCategory": None, "amountCents": 3000, "ownBaseCents": 3000}])
        self.assertNotIn("shares", shop)
        dinner = by[DINNER]
        self.assertEqual((dinner["baseCents"], dinner["ownBaseCents"], dinner["category"]), (9000, 3000, "Eating out"))
        self.assertEqual(dinner["shares"], [{"personId": SAM, "person": "Sam", "amountCents": 3000, "baseCents": 3000},
                                            {"personId": KIM, "person": "Kim", "amountCents": 3000, "baseCents": 3000}])
        taxi = by[TAXI]
        self.assertEqual((taxi["currency"], taxi["baseCents"], taxi["ownBaseCents"]), ("USD", 3000, 2400))
        self.assertEqual(taxi["shares"], [{"personId": KIM, "person": "Kim", "amountCents": 400, "baseCents": 600}])
        self.assertEqual((by[CINEMA]["account"], by[CINEMA]["ownBaseCents"]), ("Sam", 2400))
        settle = by[SETTLE]
        self.assertEqual((settle["type"], settle["account"], settle["toAccount"]), ("transfer", "Sam", "Everyday"))
        self.assertNotIn("ownBaseCents", settle)

    def test_every_field_a_caller_reads_stays(self):
        # xrnloop's ticks read `at` and `repeating`; the bar widget and scripts the rest.
        doc = self.get("/api/v1/money/transactions", **{"from": "2026-11-01", "to": "2026-11-20"})
        rent = next(t for t in doc["transactions"] if t["note"] == "Rent")
        self.assertTrue(rent["repeating"])
        self.assertFalse(rent["inBudget"])
        self.assertEqual(set(rent) - {"ownBaseCents"}, {
            "id", "at", "type", "amountCents", "currency", "baseCents", "category", "parentCategory", "account", "ledger",
            "note", "tags", "inBudget", "repeating", "hasPhoto"})

    def test_the_whole_transfer_buying_units_leaves_the_account(self):
        buy = self.get("/api/v1/money/transactions", id=str(BUY))["transactions"][0]
        self.assertEqual((buy["type"], buy["account"], buy["toAccount"]), ("transfer", "Everyday", None))


class Balances(unittest.TestCase):
    def test_a_balance_at_the_end_of_a_day_leaves_later_bills_out(self):
        w = Wallet(wallet_v4())
        sam = next(p for p in w.people if p["name"] == "Sam")
        self.assertEqual(w.balance(sam, until=ms(2026, 11, 9)), 3000)  # the dinner, not yet the cinema
        self.assertEqual(w.balance(sam, until=ms(2026, 11, 12)), 600)
        self.assertEqual(w.balance(sam), -2400)
        everyday = next(a for a in w.accounts if a["id"] == EVERYDAY)
        self.assertEqual(w.balance(everyday, until=ms(2025, 11, 2)), 300000 + 380000)

    def test_a_correction_still_starts_the_balance_before_a_day(self):
        doc = wallet_v4()
        doc["adjustments"] = [{"id": 1, "accountId": KIM, "atMillis": ms(2026, 11, 6), "beforeCents": 600, "afterCents": 1000}]
        w = Wallet(doc)
        kim = next(p for p in w.people if p["name"] == "Kim")
        self.assertEqual(w.balance(kim, until=ms(2026, 11, 6)), 600)  # before the correction: the taxi's share
        self.assertEqual(w.balance(kim, until=ms(2026, 11, 7)), 1000)
        self.assertEqual(w.balance(kim), 1000 + 3000)  # and the dinner after it

    def test_holdings_between_their_prices_and_values(self):
        w = Wallet(wallet_v4())
        h = {x["id"]: x for x in w.holdings}
        fund = w.holding_value(h[VAS], date(2026, 11, 13))  # bought two more on the 12th; the price is from 31 Oct
        self.assertEqual((fund["units"], fund["price"], fund["priceDay"], fund["valueCents"]), (12, 98.5, "2026-10-31", 118200))
        early = w.holding_value(h[BTC], date(2026, 10, 1))  # held, but no price yet
        self.assertEqual((early["units"], early["priceDay"], early["valueCents"]), (0.01, None, 0))
        self.assertEqual(w.holding_value(h[SUPER], date(2026, 11, 14))["valueCents"], 2600000)
        self.assertEqual(w.holding_value(h[CAR], date(2026, 5, 31))["valueCents"], 0)
        self.assertEqual(w.holding_value(h[FLAT], date(2026, 1, 1))["valuedOn"], "2026-01-01")
        self.assertEqual(w.holding_value(h[WATCH], date(2026, 11, 20))["valueBaseCents"], 50000)

    def test_a_copy_without_people_or_holdings_is_worth_its_accounts(self):
        doc = wallet_v4()
        for key in ("holdings", "lots", "valuations", "prices", "billShares", "billParts"):
            doc.pop(key)
        doc["accounts"] = [a for a in doc["accounts"] if a["kind"] != 2]
        worth = Wallet(doc).net_worth(date(2026, 11, 20))
        self.assertEqual(worth["netCents"], worth["byKind"]["accounts"])


# ---- the money review --------------------------------------------------------------------------


class MoneyReview(unittest.TestCase):
    def setUp(self):
        self.doc = moneyreview.build(wallet_v4(), V4_NOW)

    def test_the_month_against_its_budget_the_month_before_and_a_year_ago(self):
        m = self.doc["month"]
        self.assertEqual((m["label"], m["first"], m["last"]), ("November 2026", "2026-11-01", "2026-11-30"))
        self.assertEqual((m["spentCents"], m["budgetSpentCents"], m["outsideCents"], m["budgetCents"]), (NOV_SPENT, NOV_IN_BUDGET, 180000, 150000))
        self.assertEqual(m["earnedCents"], 400000)
        self.assertEqual(m["previous"], {"label": "October 2026", "first": "2026-10-01", "last": "2026-10-31",
                                         "spentCents": 180000 + 8000 + 5000 + 1599 + 3000 + 6000, "earnedCents": 400000})
        self.assertEqual(m["lastYear"], {"label": "November 2025", "first": "2025-11-01", "last": "2025-11-30",
                                         "spentCents": 9000 + 1499 + 1000, "earnedCents": 380000})
        self.assertEqual(m["savingsRate"], round((400000 - NOV_SPENT) / 400000, 3))
        self.assertEqual(m["open"]["spent"], "#/filter/type=0/from=2026-11-01/to=2026-11-30")

    def test_categories_that_rose_and_fell_most(self):
        m = self.doc["month"]
        self.assertEqual([(c["name"], c["changeCents"]) for c in m["up"]], [("Household", 3000), ("Food", 500)])
        self.assertEqual([(c["name"], c["changeCents"]) for c in m["down"]], [("Transport", -2600), ("Fun", -600)])
        self.assertEqual(m["up"][0]["open"], "#/filter/type=0/category=3/from=2026-11-01/to=2026-11-30")
        food = next(c for c in m["categories"] if c["name"] == "Food")
        self.assertEqual((food["cents"], food["beforeCents"]), (14500, 14000))
        self.assertEqual(sum(c["cents"] for c in m["categories"]), NOV_SPENT)

    def test_the_largest_bills_by_your_own_part(self):
        largest = self.doc["month"]["largest"]
        self.assertEqual([(b["title"], b["cents"]) for b in largest],
                         [("Rent", 180000), ("Supermarket", 10000), ("Groceries", 4500), ("Dinner", 3000), ("Taxi", 2400)])
        self.assertEqual(largest[1]["open"], f"#/bill/{SHOP}")

    def test_days_with_no_spending_count_finished_days(self):
        m = self.doc["month"]
        # 1 to 19 November; spent on the 1st, 3rd, 5th, 8th, 10th (Sam paid, but it's yours), 12th, 19th.
        self.assertEqual((m["days"], m["noSpendDays"]), (19, 12))

    def test_net_worth_from_the_day_before_to_today_by_kind(self):
        n = self.doc["month"]["netWorth"]
        self.assertEqual((n["startDay"], n["endDay"]), ("2026-10-31", "2026-11-20"))
        kinds = {k["kind"]: (k["startCents"], k["endCents"]) for k in n["byKind"]}
        self.assertEqual(kinds["people"], (0, 1200))
        self.assertEqual(kinds["shares"], (98500, 114400))
        self.assertEqual(kinds["crypto"], (105000, 120000))
        self.assertEqual(kinds["super"], (2600000, 2650000))
        self.assertEqual(kinds["vehicle"], (1200000, 1100000))
        self.assertNotIn("other", kinds)
        self.assertEqual(n["endCents"], 1765404 + 1200 + 53984400)
        self.assertEqual(n["changeCents"], n["endCents"] - n["startCents"])
        self.assertEqual(n["startCents"], sum(s for s, _ in kinds.values()))

    def test_the_year_and_the_financial_year(self):
        year, fy = self.doc["year"], self.doc["financialYear"]
        self.assertEqual((year["label"], year["first"], year["last"], year["previous"]["label"]), ("2026", "2026-01-01", "2026-12-31", "2025"))
        self.assertIsNone(year["lastYear"])
        self.assertEqual(len(year["months"]), 12)
        nov = year["months"][10]
        self.assertEqual((nov["spentCents"], nov["budgetSpentCents"], nov["outsideCents"]), (NOV_SPENT, NOV_IN_BUDGET, 180000))
        self.assertEqual(nov["open"], "#/filter/type=0/from=2026-11-01/to=2026-11-30")
        self.assertIsNone(year["months"][11]["spentCents"])  # December hasn't begun
        self.assertEqual(year["budgetCents"], 12 * 150000)
        self.assertEqual((fy["label"], fy["first"], fy["last"]), ("FY 2026–27", "2026-07-01", "2027-06-30"))
        self.assertEqual(fy["previous"]["spentCents"], 9000 + 1499 + 1000 + 9900)
        self.assertEqual([m["first"][:7] for m in fy["months"]][:2], ["2026-07", "2026-08"])
        self.assertEqual(fy["shops"][1], {"name": "Groceries", "cents": 6000 + 7000 + 8000 + 4500, "count": 4,
                                          "open": "#/filter/q=Groceries/type=0/from=2026-07-01/to=2027-06-30"})
        self.assertNotIn("months", self.doc["month"])

    def test_a_financial_year_starting_in_january_is_the_calendar_year(self):
        w = wallet_v4()
        w["settings"] = json.dumps({**json.loads(w["settings"]), "fyStartMonth": 1})
        fy = moneyreview.build(w, V4_NOW)["financialYear"]
        self.assertEqual((fy["label"], fy["first"], fy["last"]), ("FY 2026", "2026-01-01", "2026-12-31"))
        w["settings"] = json.dumps({"baseCurrency": "AUD"})  # none set: July
        self.assertEqual(moneyreview.build(w, datetime(2027, 3, 1))["financialYear"]["label"], "FY 2026–27")

    def test_subscriptions_kept_cost_a_year_from_their_last_bill(self):
        subs = self.doc["subscriptions"]
        self.assertEqual([(s["id"], s["lastCents"], s["yearCents"]) for s in subs["items"]],
                         [(STREAMLY, 1599, 1599 * 12), (CLOUD, 9900, 9900)])  # "Not a subscription" is left out
        self.assertEqual((subs["count"], subs["yearCents"], subs["monthCents"]), (2, 1599 * 12 + 9900, round((1599 * 12 + 9900) / 12)))

    def test_a_subscription_two_charges_late_has_stopped_and_counts_nothing(self):
        def with_paper(last, cadence="MONTHLY"):
            w = wallet_v4()
            w["bills"].append({"id": 990, "ledgerId": 1, "type": 0, "categoryId": SUBSCRIPTIONS, "accountId": CARD,
                               "amountCents": 1200, "currency": "AUD", "rate": 1.0, "atMillis": ms(*last, 9),
                               "offsetSeconds": int(datetime(*last, 9).astimezone().utcoffset().total_seconds()),
                               "inBudget": True, "note": "Weekend paper"})
            w["subscriptions"].append({"id": 991, "key": "weekend paper", "name": "Weekend paper", "categoryId": SUBSCRIPTIONS,
                                       "cadence": cadence, "status": 0, "recurringId": None})
            return moneyreview.build(w, V4_NOW)["subscriptions"]
        base = self.doc["subscriptions"]
        # Last charged 16 September: due 16 October and 16 November, and 3 days on is the 19th, before the 20th.
        gone = with_paper((2026, 9, 16))
        self.assertEqual((gone["count"], gone["yearCents"]), (base["count"], base["yearCents"]))
        self.assertNotIn(991, [s["id"] for s in gone["items"]])
        # A day later it is still inside: it counts.
        kept = with_paper((2026, 9, 17))
        self.assertEqual((kept["count"], kept["yearCents"]), (base["count"] + 1, base["yearCents"] + 1200 * 12))
        # Month ends as java.time's plusMonths: 31 August, 30 September, 30 October; 2 November is before the 20th.
        self.assertNotIn(991, [s["id"] for s in with_paper((2026, 8, 31))["items"]])
        # Weekly: 2 November, 9th, 16th, then 19th; 3 November is the last still counted.
        self.assertNotIn(991, [s["id"] for s in with_paper((2026, 11, 2), "WEEKLY")["items"]])
        self.assertIn(991, [s["id"] for s in with_paper((2026, 11, 3), "WEEKLY")["items"]])
        self.assertEqual(moneyreview.step_on(date(2024, 2, 29), 1), date(2025, 2, 28))
        self.assertFalse(moneyreview.stopped(date(9999, 12, 1), 12, date(2026, 1, 1)))

    def test_what_people_owe_and_are_owed(self):
        people = self.doc["people"]
        self.assertEqual((people["toYouCents"], people["byYouCents"]), (3600, -2400))
        self.assertEqual([(p["name"], p["cents"], p["open"]) for p in people["items"]],
                         [("Kim", 3600, f"#/accounts/{KIM}"), ("Sam", -2400, f"#/accounts/{SAM}")])

    def test_it_is_in_review_next_to_money_and_absent_without_a_wallet(self):
        home = tempfile.mkdtemp(prefix="xrnhub-wallet-")
        self.addCleanup(shutil.rmtree, home)
        src = Sources(home, USER)
        self.assertIsNone(review.build(src, V4_NOW, [])["moneyReview"])
        make_wallet(home, wallet_v4())
        built = review.build(Sources(home, USER), V4_NOW, [])
        self.assertEqual(built["moneyReview"]["month"]["spentCents"], NOV_SPENT)
        self.assertIsNotNone(built["money"])

    def test_an_older_copy_still_reviews(self):
        doc = wallet_v4()
        for key in ("holdings", "lots", "valuations", "prices", "billShares", "billParts", "subscriptions", "taxKinds", "views"):
            doc.pop(key)
        doc["accounts"] = [a for a in doc["accounts"] if a["kind"] != 2]
        doc["bills"] = [b for b in doc["bills"] if b["accountId"] not in (SAM, KIM)]
        got = moneyreview.build(doc, V4_NOW)
        self.assertEqual(got["subscriptions"], {"count": 0, "yearCents": 0, "monthCents": 0, "open": "#/subscriptions", "items": []})
        self.assertEqual(got["people"], {"toYouCents": 0, "byYouCents": 0, "items": []})
        self.assertEqual(got["month"]["spentCents"], NOV_SPENT - 2400 + 9000 - 3000 + 600)  # whole bills now, no cinema



class XrnwalCasesTest(unittest.TestCase):
    """The holdings cases xrnwal's phone and page are tested against (its docs/cases/holdings.json):
    the hub must give the same figures to the cent, with units kept as text as the apps keep them."""

    def test_holdings_are_worth_what_the_apps_say(self):
        with open(os.path.join(os.path.dirname(__file__), "cases", "xrnwal-holdings.json")) as f:
            cases = json.load(f)
        w = api.Wallet(cases["wallet"])
        holdings = {h["id"]: h for h in cases["wallet"]["holdings"]}
        self.assertTrue(any(isinstance(lot["units"], str) for lot in cases["wallet"]["lots"]))
        for case in cases["values"]:
            got = w.holding_value(holdings[case["holdingId"]], date.fromisoformat(case["day"]))
            for key in ("valueCents", "valueBaseCents", "costCents", "priceDay", "valuedOn"):
                self.assertEqual(got[key], case[key], f"{case['holdingId']} on {case['day']}: {key}")
        for case in cases["worth"]:
            got = w.net_worth(date.fromisoformat(case["day"]))["byKind"]
            self.assertEqual({k: got.get(k, 0) for k in case["byKind"]}, case["byKind"], case["day"])


class ArchivedLedgers(unittest.TestCase):
    """The archived-ledger case xrnwal's phone and page are tested against (its
    docs/cases/archived-ledgers.json, copy version 5): an archived ledger's bills and repeating bills
    count nowhere the hub shows them, unless that ledger is asked for, and every balance still
    counts them."""

    @classmethod
    def setUpClass(cls):
        with open(os.path.join(os.path.dirname(__file__), "cases", "xrnwal-archived-ledgers.json"), encoding="utf-8") as f:
            cls.case = json.load(f)
        cls.expected = cls.case["expected"]
        today = date.fromisoformat(cls.case["today"])
        cls.now = datetime(today.year, today.month, today.day, 15)
        year, month = map(int, cls.case["month"].split("-"))
        cls.month = {"from": date(year, month, 1).isoformat(), "to": date(year, month, calendar.monthrange(year, month)[1]).isoformat()}

    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="xrnhub-archived-")
        self.addCleanup(shutil.rmtree, self.home)
        self.wallet = json.loads(json.dumps(self.case["wallet"]))
        make_wallet(self.home, self.wallet)

    def get(self, path, **query):
        src = Sources(self.home, USER)
        return api.answer(path, api.Ask(src, None, USER, self.now, lambda name, fallback: query.get(name, fallback)))

    def test_the_case_has_a_ledger_archived_and_is_copy_version_5(self):
        self.assertEqual(self.wallet["version"], 5)
        self.assertEqual([x["id"] for x in self.wallet["ledgers"] if x["archived"]], [3])

    def test_the_api_lists_every_ledger_with_whether_it_is_archived(self):
        ledgers = self.get("/api/v1/money")["ledgers"]
        self.assertEqual(ledgers, [{"id": 1, "name": "Main", "archived": False}, {"id": 2, "name": "Trip", "archived": False},
                                   {"id": 3, "name": "Old", "archived": True}])
        self.assertEqual([x["id"] for x in ledgers if not x["archived"]], self.expected["switcher"])

    def test_the_transactions_leave_the_archived_ledger_out(self):
        doc = self.get("/api/v1/money/transactions", **self.month)
        want = self.expected["allLedgers"]
        self.assertEqual(sorted(t["id"] for t in doc["transactions"]), want["billIds"])
        self.assertEqual(doc["totals"], {"expenseCents": want["expenseCents"], "incomeCents": want["incomeCents"]})

    def test_a_ledger_asked_for_counts_archived_or_not(self):
        for picked in self.expected["picked"]:
            with self.subTest(picked["ledgers"]):
                doc = self.get("/api/v1/money/transactions", ledger=",".join(map(str, picked["ledgers"])), **self.month)
                self.assertEqual(sorted(t["id"] for t in doc["transactions"]), picked["billIds"])
                self.assertEqual(doc["totals"], {"expenseCents": picked["expenseCents"], "incomeCents": picked["incomeCents"]})

    def test_search_finds_only_what_is_in_a_ledger_in_use(self):
        src = Sources(self.home, USER)
        query = self.expected["search"]["query"]
        doc = api.answer("/api/v1/search", api.Ask(src, None, USER, self.now, lambda n, f: {"q": query}.get(n, f)))
        money = next((g["results"] for g in doc["groups"] if g["source"] == "money"), [])
        # "pho" is the start of the archived ledger's "Phone plan" too: no repeating bill of it either.
        self.assertEqual([r["id"] for r in money], [f"bill/{i}" for i in self.expected["search"]["none"]])

    def test_today_counts_the_default_ledger_and_its_budget_leaves_the_archived_ledger_out(self):
        view = daybook.money_view(self.wallet, self.now)
        # Today counts what xrnwal's Home counts as it opens, on the default ledger (picked [1]).
        want = next(p for p in self.expected["picked"] if p["ledgers"] == [self.expected["defaultLedger"]["asIs"]])
        self.assertEqual((view["monthCents"], view["earnedCents"]), (want["expenseCents"], want["incomeCents"]))
        budget = self.expected["budget"]
        self.assertEqual(view["budget"]["spentCents"], budget["totalSpentCents"])  # its bill is in the budget, still not counted
        names = {c["id"]: c["name"] for c in self.wallet["categories"]}
        # The default ledger's one expense category, with what it spent.
        (category, _), = budget["byCategory"]
        self.assertEqual(view["top"], [{"name": names[category], "cents": want["expenseCents"]}])

    def test_the_default_ledger_is_the_first_in_use(self):
        want = self.expected["defaultLedger"]
        self.assertEqual(daybook.default_ledger(self.wallet), want["asIs"])
        archived = json.loads(json.dumps(self.wallet))
        next(x for x in archived["ledgers"] if x["id"] == 1)["archived"] = True
        self.assertEqual(daybook.default_ledger(archived), want["onceMainIsArchived"])
        moved = json.loads(json.dumps(self.wallet))
        next(x for x in moved["ledgers"] if x["id"] == 2)["sort"] = -1
        self.assertEqual(daybook.default_ledger(moved), want["onceTripIsBeforeMain"])

    def test_review_leaves_the_archived_ledger_out(self):
        want = self.expected["allLedgers"]
        month = moneyreview.build(self.wallet, self.now)["month"]
        self.assertEqual((month["spentCents"], month["earnedCents"]), (want["expenseCents"], want["incomeCents"]))
        self.assertEqual(month["budgetSpentCents"], self.expected["budget"]["totalSpentCents"])
        spent = [b["id"] for b in self.wallet["bills"] if b["type"] == 0 and b["id"] in want["billIds"]]
        self.assertEqual(sorted(b["id"] for b in month["largest"]), sorted(spent))
        names = {c["id"]: c["name"] for c in self.wallet["categories"]}
        self.assertEqual([(c["name"], c["cents"]) for c in month["categories"]],
                         [(names[cid], cents) for cid, cents in self.expected["budget"]["byCategory"]])
        months = review.money(self.wallet, self.now)["months"]
        self.assertEqual((months[-1]["spentCents"], months[-1]["earnedCents"]), (self.expected["budget"]["totalSpentCents"], want["incomeCents"]))

    def test_only_repeating_bills_in_a_ledger_in_use_are_listed(self):
        rules = {r["id"]: r for r in self.wallet["recurring"]}
        listed_ = self.get("/api/v1/money")["recurring"]
        self.assertEqual([r["note"] for r in listed_], [rules[i]["note"] for i in self.expected["recording"]])

    def test_every_balance_still_counts_the_archived_ledgers_bills(self):
        doc = self.get("/api/v1/money")
        self.assertEqual([[a["id"], a["balanceCents"]] for a in doc["accounts"]], self.expected["balances"])
        for x in self.wallet["ledgers"]:
            x["archived"] = False
        make_wallet(self.home, self.wallet)
        self.assertEqual(self.get("/api/v1/money")["netWorth"], doc["netWorth"])

    def test_copies_from_before_version_5_still_read_and_one_with_nothing_archived_reads_alike(self):
        # The hub reads a copy whatever its version: a version 3 or 4 copy's ledgers have no
        # `archived`, so every one is in use, as in a version 5 copy that archived none.
        answers = []
        for version in (3, 4, 5):
            doc = json.loads(json.dumps(self.case["wallet"]))
            doc["version"] = version
            for x in doc["ledgers"]:
                if version < 5:
                    del x["archived"]
                else:
                    x["archived"] = False
            make_wallet(self.home, doc)
            answers.append((self.get("/api/v1/money"), self.get("/api/v1/money/transactions", **self.month),
                            daybook.money_view(doc, self.now), moneyreview.build(doc, self.now)))
        self.assertEqual(answers[0], answers[1])
        self.assertEqual(answers[1], answers[2])
        money, found, today, _ = answers[0]
        self.assertEqual(sorted(t["id"] for t in found["transactions"]), sorted(b["id"] for b in self.wallet["bills"]))
        self.assertEqual(today["budget"]["spentCents"], self.expected["budget"]["totalSpentCents"] + 1200)
        self.assertEqual(len(money["recurring"]), len(self.wallet["recurring"]))

    def test_the_day_log_leaves_the_archived_ledger_out(self):
        src = Sources(self.home, USER)
        found = daybook.happenings(src, HubLog(os.path.join(self.home, "hub")), self.now, date(2026, 11, 1), date(2026, 11, 15))
        in_use = sorted(b["note"] for b in self.wallet["bills"] if b["id"] in self.expected["allLedgers"]["billIds"])
        self.assertEqual(sorted(e["title"] for e in found["items"] if e["app"] == "xrnwal"), in_use)


if __name__ == "__main__":
    unittest.main()
