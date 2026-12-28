import os
import sys

import pytest

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from engine import calculate_truerank
from opr import calculate_opr

# True contribution of each team; every pair plays together
STRENGTH = {"A": 40, "B": 30, "C": 20, "D": 10}
PAIRS = [("A", "B"), ("C", "D"), ("A", "C"), ("B", "D"), ("A", "D"), ("B", "C")]
SEASON = [(pair, sum(STRENGTH[t] for t in pair)) for pair in PAIRS]


def test_recovers_each_teams_contribution():
    opr = calculate_opr(SEASON * 200)
    assert opr == pytest.approx(STRENGTH, abs=0.2)


def test_few_matches_stay_closer_to_average_than_many():
    average = 25
    few, many = calculate_opr(SEASON), calculate_opr(SEASON * 20)
    assert average < few["A"] < many["A"] < 40


def test_single_match_does_not_give_an_extreme_rating():
    # Unregularized, N would get 200 - 40 = 160 points from one lucky match
    opr = calculate_opr(SEASON * 50 + [(("A", "N"), 200)])
    assert opr["N"] < 100


def test_no_matches():
    assert calculate_opr([]) == {}


def test_leaderboard_includes_opr_and_ignores_unplayed_matches():
    def match(red, red_score, blue, blue_score):
        return {"alliances": [
            {"color": c, "score": s, "teams": [{"team": {"name": t}} for t in teams]}
            for c, s, teams in (("red", red_score, red), ("blue", blue_score, blue))]}

    played = [match(*r, *b) for r, b in zip(SEASON[::2], SEASON[1::2])] * 100
    unplayed = [match(("A", "B"), 0, ("C", "D"), 0)] * 100

    rows = calculate_truerank([], played + unplayed)

    assert {r["team_id"]: r["opr"] for r in rows} == pytest.approx(STRENGTH, abs=0.5)
