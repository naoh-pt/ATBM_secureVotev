from collections import Counter
from dataclasses import dataclass

from .common import ApiError
from .models import BallotStyle, Candidate

OPINION_MODES = {"poll", "confidence"}
NEW_BALLOT_MODES = OPINION_MODES | {"ranked"}
BALLOT_VERSION_HEADER = "X-Vote-Ballot-Version"
CONFIDENCE_LEVELS = ("Tín nhiệm cao", "Tín nhiệm", "Tín nhiệm thấp")


@dataclass(frozen=True)
class Contest:
    id: str
    title: str
    seats: int
    candidates: tuple[str, ...]


def read_ballot_style(connection, election_id: str) -> BallotStyle:
    row = connection.execute("SELECT style FROM election_ballot_styles WHERE election_id=?", (election_id,)).fetchone()
    return BallotStyle.model_validate_json(row["style"]) if row else BallotStyle()


def store_ballot_style(connection, election_id: str, style: BallotStyle | None):
    if style is None or style.mode == "single":
        connection.execute("DELETE FROM election_ballot_styles WHERE election_id=?", (election_id,))
        return
    connection.execute(
        "INSERT INTO election_ballot_styles (election_id,style) VALUES (?,?) "
        "ON CONFLICT(election_id) DO UPDATE SET style=excluded.style",
        (election_id, style.model_dump_json()),
    )


def validate_ballot_style(style: BallotStyle, candidates: list[Candidate]):
    if style.mode in OPINION_MODES:
        names = tuple(candidate.name for candidate in candidates)
        if len({name.casefold() for name in names}) != len(names):
            raise ApiError(422, "duplicate_options", "Mỗi phương án cần có tên riêng.")
        if style.mode == "confidence" and names != CONFIDENCE_LEVELS:
            raise ApiError(422, "invalid_confidence_levels", "Phiếu tín nhiệm cần đủ ba mức theo mẫu.")
        for candidate in candidates:
            if any((candidate.voter_id, candidate.use_voter_portrait, candidate.portrait is not None,
                    candidate.contact_email, candidate.contact_phone, candidate.affiliation,
                    candidate.experience, candidate.platform)):
                raise ApiError(422, "invalid_option", "Phương án chỉ cần tên và giải thích tùy chọn.")
    elif any(not candidate.description for candidate in candidates):
        raise ApiError(422, "invalid_candidates", "Hãy nhập giới thiệu cho từng ứng viên.")

    if style.mode == "positions":
        ids = {position.id for position in style.positions}
        titles = {position.title.casefold() for position in style.positions}
        if style.seats != 1 or len(ids) < 2 or len(ids) != len(style.positions) or len(titles) != len(ids):
            raise ApiError(422, "invalid_ballot_style", "Cần ít nhất hai vị trí, mỗi vị trí có tên và mã riêng.")
        if {candidate.position_id for candidate in candidates} != ids:
            raise ApiError(422, "invalid_positions", "Mỗi vị trí cần ít nhất một ứng viên và mọi ứng viên phải có vị trí.")
        return

    if style.positions or any(candidate.position_id is not None for candidate in candidates):
        raise ApiError(422, "invalid_ballot_style", "Chỉ phân ứng viên theo vị trí trong đợt bầu nhiều vị trí.")
    if style.mode == "committee" and not 2 <= style.seats <= len(candidates):
        raise ApiError(422, "invalid_seats", "Số ghế cần từ hai đến tổng số ứng viên.")
    if style.mode != "committee" and style.seats != 1:
        raise ApiError(422, "invalid_seats", "Kiểu lá phiếu này dùng giới hạn mặc định.")


def ballot_contests(style: BallotStyle, candidates: list[dict]) -> list[Contest]:
    if style.mode == "positions":
        return [
            Contest(position.id, position.title, 1,
                    tuple(candidate["id"] for candidate in candidates if candidate["position_id"] == position.id))
            for position in style.positions
        ]
    titles = {"committee": "Thành viên", "poll": "Phương án", "confidence": "Mức tín nhiệm", "ranked": "Thứ tự ưu tiên"}
    limit = len(candidates) if style.mode == "ranked" else style.seats
    return [Contest("main", titles.get(style.mode, "Ứng viên"), limit, tuple(candidate["id"] for candidate in candidates))]


def count_ballot(selections: list[str], contest_by_candidate: dict[str, Contest]) -> set[str]:
    if len(selections) != len(set(selections)):
        raise ValueError("Duplicate candidate selection")
    per_contest = Counter()
    for candidate_id in selections:
        contest = contest_by_candidate[candidate_id]
        per_contest[contest.id] += 1
        if per_contest[contest.id] > contest.seats:
            raise ValueError("Too many selections in a contest")
    return set(per_contest)


def summarize_contest(contest: Contest, counts: dict[str, int], blank: int) -> dict:
    ranked = sorted(contest.candidates, key=counts.__getitem__, reverse=True)
    positive = [candidate_id for candidate_id in ranked if counts[candidate_id] > 0]
    winners = positive[:contest.seats]
    tied = []
    if len(positive) > contest.seats and counts[winners[-1]] == counts[positive[contest.seats]]:
        cutoff = counts[winners[-1]]
        winners = [candidate_id for candidate_id in winners if counts[candidate_id] > cutoff]
        tied = [candidate_id for candidate_id in positive if counts[candidate_id] == cutoff]
    return {
        "id": contest.id,
        "title": contest.title,
        "seats": contest.seats,
        "blank_ballots": blank,
        "candidates": [{"candidate_id": candidate_id, "votes": counts[candidate_id]} for candidate_id in ranked],
        "elected_candidate_ids": winners,
        "tied_candidate_ids": tied,
        "vacant_seats": max(0, contest.seats - len(positive)),
        "pending_seats": contest.seats - len(winners) if tied else 0,
    }


def summarize_ranking(candidate_ids: tuple[str, ...], rankings: Counter[tuple[str, ...]]) -> dict:
    remaining = dict.fromkeys(candidate_ids)
    rounds = []
    result = {"rounds": rounds, "winner_id": None, "tied_candidate_ids": [], "status": "no_votes"}
    if not rankings:
        return result

    nonblank = sum(rankings.values())
    while remaining:
        counts = dict.fromkeys(remaining, 0)
        for ranking, copies in rankings.items():
            first = next((candidate_id for candidate_id in ranking if candidate_id in remaining), None)
            if first is not None:
                counts[first] += copies
        active = sum(counts.values())
        round_result = {
            "number": len(rounds) + 1,
            "active_ballots": active,
            "exhausted_ballots": nonblank - active,
            "candidates": [{"candidate_id": candidate_id, "votes": votes} for candidate_id, votes in counts.items()],
            "eliminated_candidate_id": None,
        }
        rounds.append(round_result)
        if not active:
            return result
        leader = max(counts, key=counts.__getitem__)
        if counts[leader] * 2 > active:
            result.update(status="elected", winner_id=leader)
            return result
        minimum = min(counts.values())
        last = [candidate_id for candidate_id, votes in counts.items() if votes == minimum]
        if len(last) > 1:
            result.update(status="tie", tied_candidate_ids=last)
            return result
        round_result["eliminated_candidate_id"] = last[0]
        del remaining[last[0]]
    return result
