package vn.securevote.data;

import org.json.JSONArray;
import org.json.JSONObject;

import java.util.ArrayList;
import java.util.List;
import java.util.Set;

public final class BallotDefinition {
    public record Contest(String title, int seats, List<JSONObject> candidates) {
        public int selectedCount(Set<String> selected) {
            int count = 0;
            for (JSONObject candidate : candidates) {
                if (selected.contains(candidate.optString("id"))) count++;
            }
            return count;
        }
    }

    public final String mode;
    public final List<Contest> contests;

    public BallotDefinition(JSONObject election) {
        JSONObject style = election.optJSONObject("ballot");
        mode = style == null ? "single" : style.optString("mode", "single");
        JSONArray source = election.optJSONArray("candidates");
        contests = new ArrayList<>();
        if ("positions".equals(mode)) {
            JSONArray positions = style.optJSONArray("positions");
            if (positions != null) for (int i = 0; i < positions.length(); i++) {
                JSONObject position = positions.optJSONObject(i);
                if (position != null) {
                    contests.add(new Contest(position.optString("title"), 1,
                            candidates(source, position.optString("id"))));
                }
            }
        } else {
            List<JSONObject> choices = candidates(source, null);
            int limit = ranked() ? choices.size() : style == null ? 1 : style.optInt("seats", 1);
            String title = switch (mode) {
                case "committee" -> "Thành viên";
                case "poll" -> "Phương án";
                case "confidence" -> "Mức tín nhiệm";
                case "ranked" -> "Thứ tự ưu tiên";
                default -> "Ứng viên";
            };
            contests.add(new Contest(title, limit, choices));
        }
    }

    private List<JSONObject> candidates(JSONArray source, String positionId) {
        List<JSONObject> matches = new ArrayList<>();
        if (source != null) for (int i = 0; i < source.length(); i++) {
            JSONObject candidate = source.optJSONObject(i);
            if (candidate != null && (positionId == null || positionId.equals(candidate.optString("position_id")))) {
                matches.add(candidate);
            }
        }
        return matches;
    }

    public boolean multiple() {
        return !"single".equals(mode);
    }

    public boolean ranked() {
        return "ranked".equals(mode);
    }

    public boolean opinion() {
        return "poll".equals(mode) || "confidence".equals(mode);
    }

    public String instructions(Contest contest) {
        if (ranked()) return "Chạm theo thứ tự bạn ưu tiên. Bạn có thể xếp hạng một phần danh sách.";
        if (opinion()) return "Chọn một phương án hoặc gửi phiếu trắng.";
        return "Chọn tối đa " + contest.seats() + " ứng viên.";
    }

    public int maxSelections() {
        int limit = 0;
        for (Contest contest : contests) limit += contest.seats();
        return limit;
    }

    public boolean allows(Set<String> selections) {
        if (contests.isEmpty()) return false;
        int found = 0;
        for (Contest contest : contests) {
            int count = contest.selectedCount(selections);
            if (count > contest.seats()) return false;
            found += count;
        }
        return found == selections.size();
    }
}
