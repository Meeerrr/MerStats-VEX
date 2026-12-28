"""Season-wide Offensive Power Rating (OPR)."""
import math

import numpy as np
from scipy.sparse import csr_matrix
from scipy.sparse.linalg import lsqr

# How many "average" matches each team's estimate starts with. It keeps teams with
# very few matches near the season average instead of giving them extreme ratings;
# its effect fades as a team plays more.
PRIOR_MATCHES = 2.0


def calculate_opr(alliance_scores, prior_matches=PRIOR_MATCHES):
    """
    Estimates the points each team contributes to its alliance.

    alliance_scores: list of (team names, alliance score), one entry per alliance per match.
    Every entry is an equation "sum of the teams' OPR = score". The whole season is
    solved at once by regularized least squares, so strong or weak partners are
    accounted for. Returns {team name: OPR}.
    """
    team_index = {}
    rows, cols, scores = [], [], []
    for row, (teams, score) in enumerate(alliance_scores):
        scores.append(score)
        for team in teams:
            rows.append(row)
            cols.append(team_index.setdefault(team, len(team_index)))

    if not team_index:
        return {}

    matrix = csr_matrix((np.ones(len(rows)), (rows, cols)), shape=(len(scores), len(team_index)))

    # Solve for each team's difference from the average contribution, so that the
    # prior pulls towards the average team and not towards zero points.
    average = sum(scores) / len(rows)
    difference_from_average = np.array(scores, dtype=float) - matrix.sum(axis=1).A1 * average
    solution = lsqr(matrix, difference_from_average, damp=math.sqrt(prior_matches))[0]

    return {team: float(average + solution[i]) for team, i in team_index.items()}
