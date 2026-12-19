package vn.securevote;

import android.app.AlertDialog;
import android.text.Editable;
import android.text.InputType;
import android.text.TextWatcher;
import android.view.View;
import android.widget.AdapterView;
import android.widget.CheckBox;
import android.widget.EditText;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.Spinner;
import android.widget.TextView;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.io.IOException;
import java.time.Instant;
import java.time.LocalDateTime;
import java.time.ZoneId;
import java.time.format.DateTimeFormatter;
import java.time.format.ResolverStyle;
import java.util.ArrayList;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Set;
import java.util.UUID;

import vn.securevote.data.Portraits;
import vn.securevote.data.VoteRepository;

import static vn.securevote.Design.*;

final class AdminScreens {
    private static final String ROOT = "/api/admin/";
    private static final int TEXT = InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_CAP_SENTENCES;
    private static final int MULTILINE = TEXT | InputType.TYPE_TEXT_FLAG_MULTI_LINE;
    private static final int EMAIL = InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_EMAIL_ADDRESS;
    private static final ZoneId LOCAL = ZoneId.of("Asia/Ho_Chi_Minh");
    private static final List<String> POLL_PRESET = List.of("Tán thành", "Không tán thành", "Không ý kiến");
    private static final List<String> CONFIDENCE_LEVELS = List.of("Tín nhiệm cao", "Tín nhiệm", "Tín nhiệm thấp");
    private static final DateTimeFormatter DATE = DateTimeFormatter.ofPattern("dd/MM/uuuu HH:mm", Locale.ROOT)
            .withResolverStyle(ResolverStyle.STRICT);
    private final MainActivity app;
    private final VoteRepository repository;
    private Runnable close;

    AdminScreens(MainActivity app, VoteRepository repository) {
        this.app = app;
        this.repository = repository;
    }

    void show(Runnable close) {
        this.close = close;
        dashboard();
    }

    private void dashboard() {
        page("Ban tổ chức", "Quản trị bầu chọn", close);
        app.content.addView(app.action("Đợt bầu và danh sách cử tri", true, this::loadElections));
        app.space(app.content, 8);
        app.content.addView(app.action("Tài khoản và khôi phục thiết bị", false, this::loadVoters));
        app.space(app.content, 8);
        app.content.addView(app.action("Yêu cầu hỗ trợ", false, this::loadSupport));
        app.space(app.content, 8);
        app.content.addView(app.action("Nhật ký quản trị", false, this::loadAudit));
    }

    private void loadElections() {
        app.work(() -> get("elections", "elections"), this::elections);
    }

    private void elections(JSONArray elections) {
        page("Ban tổ chức", "Đợt bầu", this::dashboard);
        app.content.addView(app.action("Tạo đợt bầu", true, () -> electionEditor(null)));
        app.space(app.content, 11);
        for (int i = 0; i < elections.length(); i++) {
            JSONObject election = elections.optJSONObject(i);
            if (election == null) continue;
            String id = election.optString("id");
            LinearLayout card = card(election.optString("title"));
            JSONObject ballot = election.optJSONObject("ballot");
            int type = ballot == null ? 0 : BallotStyleEditor.styleIndex(ballot.optString("mode"));
            app.paragraph(card, BallotStyleEditor.LABELS[Math.max(0, type)]);
            app.paragraph(card, MainActivity.date(election.opt("opens_at")) + " đến "
                    + MainActivity.date(election.opt("closes_at")));
            button(card, "Danh sách cử tri", () -> loadEligibility(election));
            switch (election.optString("status")) {
                case "upcoming" -> button(card, "Sửa thông tin và ứng viên", () -> electionEditor(election));
                case "closed" -> button(card, "Kiểm phiếu và công bố", () -> confirmPublish(id));
                case "published" -> {
                    JSONObject results = election.optJSONObject("results");
                    int total = results == null ? 0 : results.optInt("total_ballots");
                    app.paragraph(card, "Đã công bố · " + total + " phiếu tiếp nhận");
                }
            }
        }
    }

    private void electionEditor(JSONObject election) {
        boolean creating = election == null;
        String electionId = creating ? UUID.randomUUID().toString() : election.optString("id");
        page("Đợt bầu", creating ? "Tạo đợt bầu" : "Sửa đợt bầu", this::loadElections);
        EditText title = app.field(app.content, "Tên đợt bầu", "", TEXT);
        EditText description = app.field(app.content, "Mục đích và thể lệ", "", MULTILINE);
        EditText starts = app.field(app.content, "Mở phiếu (GMT+7)", "dd/mm/yyyy hh:mm", TEXT);
        EditText ends = app.field(app.content, "Đóng phiếu (GMT+7)", "dd/mm/yyyy hh:mm", TEXT);
        if (!creating) {
            title.setText(election.optString("title"));
            description.setText(election.optString("description"));
            starts.setText(editorDate(election.optString("opens_at")));
            ends.setText(editorDate(election.optString("closes_at")));
        }
        List<CandidateFields> entries = new ArrayList<>();
        BallotStyleEditor ballot = new BallotStyleEditor(entries, creating ? null : election.optJSONObject("ballot"));
        Set<String> eligibleVoters = new LinkedHashSet<>();
        if (creating) {
            app.content.addView(app.heading("Danh sách cử tri được quyền bầu", 23));
            app.paragraph(app.content, "Chọn tài khoản cử tri đang hoạt động hoặc bổ sung sau khi tạo đợt bầu.");
            TextView count = app.label("Đã chọn 0 cử tri", 14, MUTED, MEDIUM);
            count.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
            app.content.addView(count);
            app.content.addView(app.action("Chọn cử tri", false, () -> pickInitialVoters(eligibleVoters, count)));
            app.space(app.content, 12);
        }
        LinearLayout people = app.column();
        app.content.addView(people);
        people.addView(app.heading("Ứng viên", 23));
        app.space(people, 8);
        LinearLayout candidateList = app.column();
        people.addView(candidateList);
        if (creating || ballot.isOpinion()) {
            addCandidate(candidateList, entries, ballot, electionId, null);
            addCandidate(candidateList, entries, ballot, electionId, null);
        } else {
            JSONArray candidates = election.optJSONArray("candidates");
            if (candidates != null) for (int i = 0; i < candidates.length(); i++) {
                addCandidate(candidateList, entries, ballot, electionId, candidates.optJSONObject(i));
            }
        }
        people.addView(app.action("Thêm ứng viên", false, () -> addCandidate(candidateList, entries, ballot, electionId, null)));

        boolean editingPoll = !creating && ballot.isPoll();
        boolean editingConfidence = !creating && ballot.isConfidence();
        OpinionEditor opinions = new OpinionEditor(editingPoll ? election.optJSONArray("candidates") : null);
        LinearLayout confidence = app.panel(MINT, RULE, 13);
        confidence.addView(app.heading("Ba mức tín nhiệm", 23));
        app.paragraph(confidence, "Ghi người, đơn vị hoặc nội dung cần đánh giá trong tên đợt bầu.");
        for (String level : CONFIDENCE_LEVELS) app.paragraph(confidence, level);
        app.content.addView(confidence);
        ballot.onModeChange = () -> {
            people.setVisibility(ballot.isOpinion() ? View.GONE : View.VISIBLE);
            opinions.area.setVisibility(ballot.isPoll() ? View.VISIBLE : View.GONE);
            confidence.setVisibility(ballot.isConfidence() ? View.VISIBLE : View.GONE);
        };
        ballot.onModeChange.run();
        app.space(app.content, 8);
        app.content.addView(app.action(creating ? "Tạo đợt bầu" : "Lưu thay đổi", true, () -> {
            Instant start;
            Instant end;
            try {
                start = LocalDateTime.parse(MainActivity.string(starts), DATE).atZone(LOCAL).toInstant();
            } catch (RuntimeException invalid) {
                starts.setError("Dùng định dạng dd/mm/yyyy hh:mm.");
                return;
            }
            try {
                end = LocalDateTime.parse(MainActivity.string(ends), DATE).atZone(LOCAL).toInstant();
                if (!end.isAfter(start)) throw new IllegalArgumentException();
            } catch (RuntimeException invalid) {
                ends.setError("Thời điểm đóng phải sau thời điểm mở.");
                return;
            }
            if (!filled(title, "Nhập tên đợt bầu.") || !filled(description, "Nhập mục đích và thể lệ.")
                    || !ballot.valid()) return;
            if (ballot.isPoll() && !opinions.valid()) return;
            for (CandidateFields entry : ballot.isOpinion() ? List.<CandidateFields>of() : entries) {
                if (!filled(entry.name, "Nhập họ tên ứng viên.") || !filled(entry.bio, "Nhập giới thiệu ứng viên.")) return;
                if (entry.contact != null && !entry.contact.valid()) return;
                if (entry.id == null && entry.portrait.selected() == null && !entry.useProfilePhoto.isChecked()) {
                    entry.portrait.requirePhoto();
                    return;
                }
            }
            JSONObject body;
            try {
                JSONArray candidates = ballot.isPoll() ? opinions.payload() : new JSONArray();
                if (ballot.isConfidence()) {
                    JSONArray previous = editingConfidence ? election.optJSONArray("candidates") : null;
                    for (int position = 0; position < CONFIDENCE_LEVELS.size(); position++) {
                        JSONObject option = new JSONObject().put("name", CONFIDENCE_LEVELS.get(position));
                        JSONObject original = previous == null ? null : previous.optJSONObject(position);
                        if (original != null) {
                            option.put("id", original.optString("id"));
                            option.put("description", original.optString("description"));
                        }
                        candidates.put(option);
                    }
                }
                for (CandidateFields fields : ballot.isOpinion() ? List.<CandidateFields>of() : entries) {
                    JSONObject candidate = new JSONObject();
                    if (fields.id != null) candidate.put("id", fields.id);
                    if (fields.voterId != null) candidate.put("voter_id", fields.voterId);
                    if (ballot.isPositions()) candidate.put("position_id", fields.positionId);
                    candidate.put("name", MainActivity.string(fields.name));
                    candidate.put("affiliation", MainActivity.string(fields.affiliation));
                    candidate.put("description", MainActivity.string(fields.bio));
                    candidate.put("experience", MainActivity.string(fields.experience));
                    candidate.put("platform", MainActivity.string(fields.platform));
                    if (fields.contact != null) fields.contact.addTo(candidate);
                    byte[] jpeg = fields.portrait.selected();
                    if (jpeg != null) candidate.put("portrait", Portraits.encode(jpeg));
                    else if (fields.useProfilePhoto.isChecked()) candidate.put("use_voter_portrait", true);
                    candidates.put(candidate);
                }
                body = new JSONObject().put("title", MainActivity.string(title))
                        .put("id", electionId)
                        .put("description", MainActivity.string(description)).put("opens_at", start.toString())
                        .put("closes_at", end.toString()).put("candidates", candidates).put("ballot", ballot.payload());
                if (creating) body.put("eligible_voter_ids", new JSONArray(eligibleVoters));
            } catch (IOException | JSONException invalid) {
                app.dialog("Dữ liệu chưa hợp lệ", "Kiểm tra lại thông tin đợt bầu.");
                return;
            }
            app.hideKeyboard();
            String path = ROOT + "elections" + (creating ? "" : "/" + electionId);
            app.work(() -> repository.adminRequest(creating ? "POST" : "PUT", path, body),
                    result -> {
                        app.clearCandidatePortraits();
                        loadElections();
                    });
        }));
    }

    private void pickInitialVoters(Set<String> selected, TextView count) {
        app.hideKeyboard();
        app.work(() -> get("voters", "voters"), voters -> {
            List<String> ids = new ArrayList<>();
            List<String> labels = new ArrayList<>();
            for (int i = 0; i < voters.length(); i++) {
                JSONObject voter = voters.optJSONObject(i);
                if (voter == null || !"active".equals(voter.optString("status"))) continue;
                ids.add(voter.optString("id"));
                labels.add(voterName(voter) + "\n" + voter.optString("email"));
            }
            if (ids.isEmpty()) {
                selected.clear();
                count.setText(R.string.no_voters_selected);
                app.dialog("Chưa có cử tri đang hoạt động", "Bạn có thể tạo đợt bầu và xét quyền sau.");
                return;
            }
            boolean[] checked = new boolean[ids.size()];
            for (int i = 0; i < ids.size(); i++) checked[i] = selected.contains(ids.get(i));
            app.showDialog(new AlertDialog.Builder(app).setTitle("Chọn cử tri được quyền bầu")
                    .setMultiChoiceItems(labels.toArray(new String[0]), checked,
                            (dialog, index, chosen) -> {
                                if (app.recordInteraction()) checked[index] = chosen;
                            })
                    .setPositiveButton("Xong", (dialog, which) -> {
                        if (!app.recordInteraction()) return;
                        selected.clear();
                        for (int i = 0; i < ids.size(); i++) if (checked[i]) selected.add(ids.get(i));
                        count.setText(String.format(Locale.getDefault(), "Đã chọn %d cử tri", selected.size()));
                    })
                    .setNegativeButton("Hủy", null));
        });
    }

    private void addCandidate(LinearLayout list, List<CandidateFields> entries,
                              BallotStyleEditor ballot, String electionId, JSONObject candidate) {
        if (entries.size() >= 20) {
            app.dialog("Đã đủ 20 ứng viên", "Bạn có thể sửa thông tin hoặc bỏ bớt ứng viên.");
            return;
        }
        LinearLayout form = app.panel(CARD, RULE, 12);
        LinearLayout source = app.column();
        form.addView(source);
        EditText name = app.field(form, "Tên ứng viên", "", TEXT);
        EditText affiliation = app.field(form, "Đơn vị hoặc vai trò", "", TEXT);
        EditText bio = app.field(form, "Giới thiệu", "", MULTILINE);
        EditText experience = app.field(form, "Kinh nghiệm", "Thông tin công khai", MULTILINE);
        EditText platform = app.field(form, "Chương trình hành động", "Thông tin công khai", MULTILINE);
        String id = candidate == null ? null : candidate.optString("id");
        PortraitField portrait = new PortraitField(app, "Ảnh chân dung công khai",
                "Ảnh hiển thị cho cử tri trong hồ sơ ứng viên.");
        form.addView(portrait);
        CheckBox useProfilePhoto = new CheckBox(app);
        useProfilePhoto.setText(R.string.use_voter_portrait);
        useProfilePhoto.setVisibility(View.GONE);
        form.addView(useProfilePhoto);
        app.space(form, 8);
        if (candidate != null) {
            name.setText(candidate.optString("name"));
            affiliation.setText(candidate.optString("affiliation"));
            bio.setText(candidate.optString("description"));
            experience.setText(VoterDetailsForm.value(candidate, "experience"));
            platform.setText(VoterDetailsForm.value(candidate, "platform"));
            if (candidate.optBoolean("has_portrait")) {
                app.candidatePortrait(electionId, id, portrait::existing);
            }
        }
        CandidateFields fields = new CandidateFields(id, name, affiliation, bio, experience, platform, portrait, useProfilePhoto);
        if (candidate != null) {
            fields.voterId = candidate.optString("voter_id", null);
            fields.positionId = candidate.optString("position_id", "");
        }
        ballot.bindCandidate(form, fields);
        if (fields.voterId != null) app.paragraph(source, "Đã chọn từ danh sách cử tri");
        else if (id == null) source.addView(app.action("Chọn từ danh sách cử tri", false,
                () -> pickCandidateSource(source, fields, entries)));
        addContactEditor(form, electionId, fields);
        entries.add(fields);
        form.addView(app.action("Bỏ ứng viên này", false, () -> {
            if (entries.size() <= 2) {
                app.dialog("Cần ít nhất hai ứng viên", "Mỗi đợt bầu cần từ 2 đến 20 ứng viên.");
                return;
            }
            entries.remove(fields);
            list.removeView(form);
        }));
        list.addView(form);
        app.space(list, 8);
    }

    private void pickCandidateSource(LinearLayout source, CandidateFields candidate, List<CandidateFields> entries) {
        app.hideKeyboard();
        app.work(() -> repository.adminRequest("GET", ROOT + "candidate-sources", null).getJSONArray("voters"), voters -> {
            List<JSONObject> available = new ArrayList<>();
            List<String> labels = new ArrayList<>();
            for (int i = 0; i < voters.length(); i++) {
                JSONObject voter = voters.optJSONObject(i);
                String id = voter.optString("id");
                if (entries.stream().anyMatch(entry -> id.equals(entry.voterId))) continue;
                available.add(voter);
                labels.add(voter.optString("full_name") + "\n" + voter.optString("email"));
            }
            if (available.isEmpty()) {
                app.dialog("Không còn cử tri để chọn", "Danh sách chỉ gồm tài khoản cử tri đang hoạt động và chưa được chọn làm ứng viên.");
                return;
            }
            app.showDialog(new AlertDialog.Builder(app).setTitle("Chọn cử tri")
                    .setItems(labels.toArray(new String[0]), (dialog, index) -> {
                        if (!app.recordInteraction()) return;
                        JSONObject voter = available.get(index);
                        candidate.voterId = voter.optString("id");
                        candidate.name.setText(voter.optString("full_name"));
                        candidate.affiliation.setText(VoterDetailsForm.value(voter, "affiliation"));
                        candidate.useProfilePhoto.setVisibility(voter.optBoolean("has_portrait") ? View.VISIBLE : View.GONE);
                        source.removeAllViews();
                        app.paragraph(source, "Cử tri đã chọn · " + voter.optString("email"));
                        candidate.bio.requestFocus();
                    }).setNegativeButton("Hủy", null));
        });
    }

    private void addContactEditor(LinearLayout form, String electionId, CandidateFields candidate) {
        LinearLayout contactArea = app.column();
        contactArea.addView(app.action("Thông tin liên hệ riêng", false, () -> {
            if (candidate.id == null) {
                showContactEditor(contactArea, candidate, new JSONObject());
            } else {
                app.work(() -> repository.adminCandidateProfile(electionId, candidate.id),
                        profile -> showContactEditor(contactArea, candidate, profile));
            }
        }));
        form.addView(contactArea);
        app.space(form, 8);
    }

    private void showContactEditor(LinearLayout into, CandidateFields candidate, JSONObject profile) {
        into.removeAllViews();
        app.paragraph(into, "Thông tin liên hệ dưới đây dành cho ban bầu cử.");
        app.space(into, 9);
        candidate.contact = new CandidateContact(app, into, profile);
    }

    private String editorDate(String iso) {
        try {
            return DATE.format(Instant.parse(iso).atZone(LOCAL));
        } catch (RuntimeException invalid) {
            return "";
        }
    }

    private void confirmPublish(String id) {
        app.confirm("Công bố kết quả?", "Số phiếu của từng ứng viên sẽ được công khai sau khi kiểm phiếu.",
                "Kiểm phiếu và công bố", () ->
                        app.work(() -> repository.adminRequest("POST", ROOT + "elections/" + id + "/publish",
                                new JSONObject()), result -> loadElections()));
    }

    private void loadEligibility(JSONObject election) {
        String path = "elections/" + election.optString("id") + "/eligibility";
        app.work(() -> get(path, "voters"), roster -> eligibility(election, path, roster));
    }

    private void eligibility(JSONObject election, String path, JSONArray roster) {
        page("Đợt bầu", "Danh sách cử tri", this::loadElections);
        app.paragraph(app.content, election.optString("title"));
        app.space(app.content, 11);
        boolean open = "upcoming".equals(election.optString("status")) || "open".equals(election.optString("status"));
        if (open) button(app.content, "Cập nhật theo email", () -> editEligibility(election, path, "", ""));
        app.space(app.content, 9);
        for (int i = 0; i < roster.length(); i++) {
            JSONObject voter = roster.optJSONObject(i);
            if (voter == null) continue;
            String email = voter.optString("email");
            String state = voter.optString("eligibility");
            LinearLayout card = card(voterName(voter));
            app.paragraph(card, email + " · " + eligibilityLabel(state));
            String reason = voter.optString("reason");
            if (!reason.trim().isEmpty() && !"null".equals(reason)) app.paragraph(card, reason);
            if (!voter.isNull("id")) button(card, "Xem hồ sơ cử tri",
                    () -> openVoterProfile(voter, () -> loadEligibility(election)));
            if (voter.optBoolean("vote_submitted")) app.paragraph(card, "Đã sử dụng quyền bầu");
            else if (open) button(card, "Xét quyền bầu", () -> editEligibility(election, path, email, state));
        }
    }

    private String eligibilityLabel(String state) {
        return switch (state) {
            case "approved" -> "Đủ điều kiện";
            case "ineligible" -> "Chưa đủ điều kiện";
            default -> "Chờ xác minh";
        };
    }

    private void editEligibility(JSONObject election, String path, String address, String status) {
        page("Danh sách cử tri", "Xét quyền bầu", () -> loadEligibility(election));
        EditText email = app.field(app.content, "Email", "", EMAIL);
        email.setText(address);
        String[] keys = {"pending", "approved", "ineligible"};
        Spinner state = app.choices(app.content, "Quyết định", new String[]{"Chờ xác minh", "Đủ điều kiện", "Chưa đủ điều kiện"});
        for (int i = 0; i < keys.length; i++) if (keys[i].equals(status)) state.setSelection(i);
        EditText reason = app.field(app.content, "Căn cứ quyết định", "Thông tin đã đối chiếu", MULTILINE);
        app.content.addView(app.action("Lưu quyết định", true, () -> {
            if (!filled(email, "Nhập email cử tri.") || !filled(reason, "Nhập căn cứ quyết định.")) return;
            String value = MainActivity.string(email);
            String explanation = MainActivity.string(reason);
            String selection = keys[state.getSelectedItemPosition()];
            app.hideKeyboard();
            app.work(() -> repository.adminRequest("PUT", ROOT + path, new JSONObject()
                    .put("email", value).put("eligibility", selection).put("reason", explanation)),
                    result -> loadEligibility(election));
        }));
    }

    private void loadVoters() {
        app.work(() -> get("voters", "voters"), this::voters);
    }

    private void voters(JSONArray voters) {
        page("Ban tổ chức", "Tài khoản cử tri", this::dashboard);
        if (voters.length() == 0) app.paragraph(app.content, "Chưa có tài khoản.");
        for (int i = 0; i < voters.length(); i++) {
            JSONObject voter = voters.optJSONObject(i);
            if (voter == null) continue;
            LinearLayout card = card(voterName(voter));
            app.paragraph(card, voter.optString("email") + " · "
                    + ("active".equals(voter.optString("status")) ? "Đang hoạt động" : "Chờ xác minh"));
            button(card, "Xem hồ sơ cử tri", () -> openVoterProfile(voter, this::loadVoters));
            if ("active".equals(voter.optString("status"))) {
                button(card, "Cấp lại mã kích hoạt", () -> recoverDevice(voter, false));
            }
        }
    }

    private void recoverDevice(JSONObject item, boolean fromSupport) {
        Runnable back = fromSupport ? this::loadSupport : this::loadVoters;
        page(fromSupport ? "Yêu cầu hỗ trợ" : "Tài khoản cử tri", "Cấp lại mã kích hoạt", back);
        app.paragraph(app.content, "Cấp mã cho " + item.optString("email")
                + " sẽ thu hồi thiết bị, phiên đăng nhập và mã kích hoạt cũ.");
        app.space(app.content, 10);
        EditText reason = app.field(app.content, "Căn cứ xác minh danh tính", "", MULTILINE);
        CheckBox verified = new CheckBox(app);
        verified.setText(R.string.identity_verified);
        app.content.addView(verified);
        app.content.addView(app.action("Cấp mã kích hoạt", true, () -> {
            if (!filled(reason, "Nhập căn cứ xác minh.")) return;
            if (!verified.isChecked()) {
                app.dialog("Cần xác minh danh tính", "Đánh dấu xác nhận sau khi đối chiếu danh tính cử tri.");
                return;
            }
            String explanation = MainActivity.string(reason);
            String path = fromSupport ? "support/" + item.optString("id") + "/reissue"
                    : "voters/" + item.optString("id") + "/recover";
            app.hideKeyboard();
            app.work(() -> repository.adminRequest("POST", ROOT + path,
                    new JSONObject().put("reason", explanation).put("identity_verified", true)), result -> {
                page("Hoàn tất cấp mã", "Đã cấp mã kích hoạt", back);
                showActivation(result);
                app.content.addView(app.action("Về danh sách", true, back));
            });
        }));
    }

    private void showActivation(JSONObject result) {
        String code = result.optString("activation_code");
        app.dialog("Mã kích hoạt dùng một lần", code + "\nHạn dùng " + MainActivity.date(result.opt("activation_expires_at"))
                + "\n\nChuyển trực tiếp qua kênh liên hệ đã xác minh.");
    }

    private static String voterName(JSONObject voter) {
        String name = VoterDetailsForm.value(voter, "full_name");
        return name.isEmpty() ? voter.optString("email") : name;
    }

    private void openVoterProfile(JSONObject voter, Runnable back) {
        String id = voter.optString("id");
        app.work(() -> repository.voterProfile(id), profile -> {
            page("Ban bầu cử", "Hồ sơ cử tri", back);
            PortraitField.Avatar avatar = new PortraitField.Avatar(app, "");
            app.content.addView(avatar, new LinearLayout.LayoutParams(app.dp(132), app.dp(132)));
            if (profile.optBoolean("has_portrait")) {
                app.loadPortrait(() -> repository.voterPortrait(id), avatar::show);
            }
            app.space(app.content, 10);
            app.content.addView(app.heading(voterName(profile), 24));
            app.paragraph(app.content, profile.optString("email"));
            VoterDetailsForm.show(app, app.content, profile);
            app.space(app.content, 8);
            app.content.addView(app.heading("Căn cước công dân", 20));
            String citizenId = VoterDetailsForm.value(profile, "citizen_id");
            if (citizenId.isEmpty()) {
                app.paragraph(app.content, "Hồ sơ chưa có số và ảnh căn cước.");
            } else {
                app.paragraph(app.content, citizenId);
                app.content.addView(app.action("Xem ảnh căn cước", false,
                        () -> app.work(() -> Portraits.decode(repository.voterIdentityPhoto(id)), bitmap -> {
                            ImageView image = new ImageView(app);
                            image.setAdjustViewBounds(true);
                            image.setImageBitmap(bitmap);
                            image.setContentDescription("Ảnh căn cước của cử tri");
                            app.showDialog(new AlertDialog.Builder(app).setTitle("Ảnh căn cước")
                                    .setView(image).setPositiveButton("Đóng", null));
                        })));
            }
        });
    }

    private void loadSupport() {
        app.work(() -> get("support", "requests"), this::support);
    }

    private void support(JSONArray requests) {
        page("Ban tổ chức", "Yêu cầu hỗ trợ", this::dashboard);
        if (requests.length() == 0) app.paragraph(app.content, "Chưa có yêu cầu hỗ trợ.");
        for (int i = 0; i < requests.length(); i++) {
            JSONObject request = requests.optJSONObject(i);
            if (request == null) continue;
            LinearLayout card = card(request.optString("full_name", request.optString("email")));
            String status = switch (request.optString("status")) {
                case "in_review" -> "Đang xử lý";
                case "resolved" -> "Đã phản hồi";
                default -> "Mới tiếp nhận";
            };
            app.paragraph(card, request.optString("email") + " · " + status);
            app.paragraph(card, request.optString("message"));
            boolean resolved = "resolved".equals(request.optString("status"));
            if (resolved) app.paragraph(card, request.optString("resolution"));
            else {
                button(card, "Phản hồi", () -> respond(request));
                if ("device".equals(request.optString("category")) && "active".equals(request.optString("account_status"))) {
                    button(card, "Cấp mã và hoàn tất", () -> recoverDevice(request, true));
                }
            }
        }
    }

    private void respond(JSONObject request) {
        page("Yêu cầu hỗ trợ", "Phản hồi cử tri", this::loadSupport);
        app.paragraph(app.content, request.optString("message"));
        app.space(app.content, 9);
        Spinner status = app.choices(app.content, "Trạng thái", new String[]{"Đang xử lý", "Đã phản hồi"});
        EditText reply = app.field(app.content, "Phản hồi", "", MULTILINE);
        if (!request.isNull("resolution")) reply.setText(request.optString("resolution"));
        app.content.addView(app.action("Lưu phản hồi", true, () -> {
            if (!filled(reply, "Nhập phản hồi cho cử tri.")) return;
            String outcome = status.getSelectedItemPosition() == 0 ? "in_review" : "resolved";
            String response = MainActivity.string(reply);
            app.hideKeyboard();
            app.work(() -> repository.adminRequest("PUT", ROOT + "support/" + request.optString("id"),
                    new JSONObject().put("status", outcome).put("resolution", response)), ignored -> loadSupport());
        }));
    }

    private void loadAudit() {
        app.work(() -> get("audit", "events"), events -> {
            page("Ban tổ chức", "Nhật ký quản trị", this::dashboard);
            if (events.length() == 0) app.paragraph(app.content, "Chưa ghi nhận hoạt động.");
            for (int i = 0; i < events.length(); i++) {
                JSONObject event = events.optJSONObject(i);
                if (event == null) continue;
                LinearLayout card = card(auditTitle(event.optString("action")));
                String actor = event.optString("actor");
                if ("operator.account-setup".equals(actor)) actor = "Ban bầu cử";
                if ("system".equals(actor)) actor = "Hệ thống";
                app.paragraph(card, actor + " · " + MainActivity.date(event.opt("created_at")));
                String subject = VoterDetailsForm.value(event, "subject_label");
                if (subject.isEmpty()) subject = VoterDetailsForm.value(event, "subject");
                if (!subject.trim().isEmpty()) app.paragraph(card, subject);
                String reason = VoterDetailsForm.value(event, "reason");
                if (!reason.trim().isEmpty()) app.paragraph(card, reason);
            }
        });
    }

    private String auditTitle(String action) {
        return switch (action) {
            case "account.bootstrapped", "account.registered" -> "Tạo tài khoản";
            case "account.activated" -> "Kích hoạt tài khoản";
            case "account.profile_updated" -> "Cập nhật hồ sơ";
            case "account.password_changed" -> "Đổi mật khẩu";
            case "account.login_updated" -> "Cập nhật thông tin đăng nhập";
            case "accounts.created" -> "Tạo danh sách tài khoản";
            case "accounts.login_prepared" -> "Cấp thông tin đăng nhập";
            case "auth.signed_in" -> "Đăng nhập";
            case "auth.signed_out" -> "Đăng xuất";
            case "auth.refresh_reuse" -> "Thu hồi phiên bất thường";
            case "device.enrolled" -> "Đăng ký thiết bị";
            case "device.revoked" -> "Thu hồi thiết bị";
            case "device.recovery_authorized" -> "Cấp mã kích hoạt thiết bị";
            case "election.created" -> "Tạo đợt bầu";
            case "election.edited" -> "Cập nhật đợt bầu";
            case "election.published" -> "Công bố kết quả";
            case "election.closed_early" -> "Kết thúc sớm đợt bầu demo";
            case "eligibility.approved" -> "Xác nhận đủ điều kiện bầu";
            case "eligibility.ineligible" -> "Xác nhận chưa đủ điều kiện bầu";
            case "eligibility.pending" -> "Đưa vào danh sách chờ xác minh";
            case "candidate.contact_viewed" -> "Xem liên hệ ứng viên";
            case "voter.profile_viewed" -> "Xem hồ sơ cử tri";
            case "voter.portrait_viewed" -> "Xem ảnh hồ sơ";
            case "support.opened", "support.open" -> "Tiếp nhận yêu cầu hỗ trợ";
            case "support.in_review" -> "Đang xử lý yêu cầu hỗ trợ";
            case "support.resolved" -> "Hoàn tất yêu cầu hỗ trợ";
            default -> action;
        };
    }

    private JSONArray get(String path, String key) throws Exception {
        return repository.adminRequest("GET", ROOT + path, null).getJSONArray(key);
    }

    private void page(String breadcrumb, String title, Runnable back) {
        app.screen(breadcrumb, back);
        app.content.addView(app.heading(title, 33));
        app.space(app.content, 14);
    }

    private LinearLayout card(String title) {
        LinearLayout card = app.panel(CARD, RULE, 13);
        card.addView(app.heading(title, 20));
        app.content.addView(card);
        app.space(app.content, 8);
        return card;
    }

    private void button(LinearLayout into, String text, Runnable click) {
        app.space(into, 8);
        into.addView(app.action(text, false, click));
    }

    private boolean filled(EditText field, String error) {
        if (!MainActivity.string(field).isEmpty()) return true;
        field.setError(error);
        return false;
    }

    private final class BallotStyleEditor {
        static final String[] LABELS = {"Bầu một người", "Bầu một ban nhiều thành viên", "Bầu theo nhiều vị trí",
                "Biểu quyết và lấy ý kiến", "Bỏ phiếu tín nhiệm", "Bầu theo thứ tự ưu tiên"};
        private static final String[] MODES = {"single", "committee", "positions", "poll", "confidence", "ranked"};
        private final List<CandidateFields> candidates;
        private final List<PositionFields> positions = new ArrayList<>();
        private final Spinner mode;
        private final LinearLayout seatArea;
        private final EditText seats;
        private final LinearLayout positionArea;
        private final LinearLayout positionList;
        private final TextView rankedHint;
        private Runnable onModeChange;

        BallotStyleEditor(List<CandidateFields> candidates, JSONObject existing) {
            this.candidates = candidates;
            LinearLayout area = app.panel(CARD, RULE, 13);
            mode = app.choices(area, "Kiểu lá phiếu", LABELS);
            seatArea = app.column();
            seats = app.field(seatArea, "Số ghế trong ban", "Ví dụ 3", InputType.TYPE_CLASS_NUMBER);
            seatArea.setVisibility(View.GONE);
            area.addView(seatArea);
            positionArea = app.column();
            app.paragraph(positionArea, "Mỗi vị trí bầu một người. Gán vị trí cho từng ứng viên sau khi đặt tên.");
            positionList = app.column();
            positionArea.addView(positionList);
            positionArea.addView(app.action("Thêm vị trí", false, () -> addPosition(null)));
            positionArea.setVisibility(View.GONE);
            area.addView(positionArea);
            rankedHint = app.label("Cử tri xếp hạng ứng viên. Sau mỗi vòng, phiếu của ứng viên bị loại chuyển sang ưu tiên tiếp theo. Đồng phiếu ở bước loại cần xử lý theo thể lệ.", 14, MUTED, MEDIUM);
            area.addView(rankedHint);
            app.content.addView(area);
            app.space(app.content, 12);

            int initial = existing == null ? 0 : styleIndex(existing.optString("mode"));
            seats.setText(String.valueOf(initial == 1 ? existing.optInt("seats", 2) : 2));
            JSONArray stored = existing == null ? null : existing.optJSONArray("positions");
            if (stored != null) for (int i = 0; i < stored.length(); i++) {
                JSONObject position = stored.optJSONObject(i);
                if (position != null) addPosition(position);
            }
            mode.setSelection(initial);
            mode.setOnItemSelectedListener(new AdapterView.OnItemSelectedListener() {
                @Override public void onItemSelected(AdapterView<?> parent, View view, int position, long id) {
                    showMode();
                }

                @Override public void onNothingSelected(AdapterView<?> parent) {}
            });
            showMode();
        }

        static int styleIndex(String mode) {
            for (int i = 0; i < MODES.length; i++) if (MODES[i].equals(mode)) return i;
            return 0;
        }

        boolean isPositions() {
            return "positions".equals(selectedMode());
        }

        boolean isPoll() {
            return "poll".equals(selectedMode());
        }

        boolean isConfidence() {
            return "confidence".equals(selectedMode());
        }

        boolean isOpinion() {
            return isPoll() || isConfidence();
        }

        private String selectedMode() {
            return MODES[Math.max(0, mode.getSelectedItemPosition())];
        }

        private void showMode() {
            seatArea.setVisibility(mode.getSelectedItemPosition() == 1 ? View.VISIBLE : View.GONE);
            positionArea.setVisibility(isPositions() ? View.VISIBLE : View.GONE);
            rankedHint.setVisibility("ranked".equals(selectedMode()) ? View.VISIBLE : View.GONE);
            if (isPositions() && positions.isEmpty()) {
                addPosition(null);
                addPosition(null);
            }
            updateCandidateButtons();
            if (onModeChange != null) onModeChange.run();
        }

        private void addPosition(JSONObject existing) {
            if (positions.size() >= 20) {
                app.dialog("Đã đủ 20 vị trí", "Bỏ một vị trí nếu cần thêm vị trí khác.");
                return;
            }
            String id = existing == null ? UUID.randomUUID().toString() : existing.optString("id");
            LinearLayout row = app.panel(PAPER, RULE, 10);
            EditText title = app.field(row, "Tên vị trí", "Ví dụ Trưởng ban", TEXT);
            if (existing != null) title.setText(existing.optString("title"));
            PositionFields position = new PositionFields(id, title);
            positions.add(position);
            title.addTextChangedListener(new TextWatcher() {
                @Override public void beforeTextChanged(CharSequence s, int start, int count, int after) {}
                @Override public void onTextChanged(CharSequence s, int start, int before, int count) {
                    updateCandidateButtons();
                }
                @Override public void afterTextChanged(Editable s) {}
            });
            row.addView(app.action("Bỏ vị trí", false, () -> {
                positions.remove(position);
                positionList.removeView(row);
                for (CandidateFields candidate : candidates) {
                    if (id.equals(candidate.positionId)) candidate.positionId = "";
                }
                updateCandidateButtons();
            }));
            LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(-1, -2);
            params.bottomMargin = app.dp(7);
            positionList.addView(row, params);
        }

        void bindCandidate(LinearLayout into, CandidateFields candidate) {
            candidate.positionButton = app.action("Chọn vị trí ứng cử", false, () -> {
                if (positions.isEmpty()) {
                    app.dialog("Chưa có vị trí", "Thêm vị trí trong phần Kiểu lá phiếu.");
                    return;
                }
                List<PositionFields> available = new ArrayList<>(positions);
                String[] labels = new String[available.size()];
                for (int i = 0; i < labels.length; i++) labels[i] = positionName(available.get(i));
                app.showDialog(new AlertDialog.Builder(app).setTitle("Vị trí ứng cử").setItems(labels, (dialog, index) -> {
                    if (!app.recordInteraction()) return;
                    candidate.positionId = available.get(index).id();
                    updateCandidateButton(candidate);
                }).setNegativeButton("Hủy", null));
            });
            into.addView(candidate.positionButton);
            updateCandidateButton(candidate);
        }

        private String positionName(PositionFields position) {
            String name = MainActivity.string(position.title());
            return name.isEmpty() ? "Vị trí " + (positions.indexOf(position) + 1) : name;
        }

        private void updateCandidateButtons() {
            for (CandidateFields candidate : candidates) updateCandidateButton(candidate);
        }

        private void updateCandidateButton(CandidateFields candidate) {
            candidate.positionButton.setVisibility(isPositions() ? View.VISIBLE : View.GONE);
            for (PositionFields position : positions) {
                if (position.id().equals(candidate.positionId)) {
                    candidate.positionButton.setText(app.getString(R.string.candidate_position, positionName(position)));
                    return;
                }
            }
            candidate.positionButton.setText(R.string.choose_candidate_position);
        }

        boolean valid() {
            if (isPositions()) {
                if (positions.size() < 2) {
                    app.dialog("Cần ít nhất hai vị trí", "Thêm vị trí trong phần Kiểu lá phiếu.");
                    return false;
                }
                for (PositionFields position : positions) {
                    if (!filled(position.title(), "Nhập tên vị trí.")) return false;
                    if (candidates.stream().noneMatch(candidate -> position.id().equals(candidate.positionId))) {
                        app.dialog("Vị trí chưa có ứng viên", "Chọn ứng viên cho " + positionName(position) + ".");
                        return false;
                    }
                }
                for (CandidateFields candidate : candidates) {
                    if (positions.stream().noneMatch(position -> position.id().equals(candidate.positionId))) {
                        app.dialog("Ứng viên chưa có vị trí", MainActivity.string(candidate.name));
                        return false;
                    }
                }
            } else if (mode.getSelectedItemPosition() == 1) {
                int count;
                try {
                    count = Integer.parseInt(MainActivity.string(seats));
                } catch (NumberFormatException error) {
                    count = 0;
                }
                if (count < 2 || count > candidates.size()) {
                    seats.setError("Nhập số ghế từ 2 đến số ứng viên.");
                    return false;
                }
            }
            return true;
        }

        JSONObject payload() throws JSONException {
            int selected = mode.getSelectedItemPosition();
            JSONArray listed = new JSONArray();
            if (isPositions()) for (PositionFields position : positions) {
                listed.put(new JSONObject().put("id", position.id()).put("title", MainActivity.string(position.title())));
            }
            return new JSONObject().put("mode", MODES[selected])
                    .put("seats", selected == 1 ? Integer.parseInt(MainActivity.string(seats)) : 1)
                    .put("positions", listed);
        }
    }

    private final class OpinionEditor {
        private final LinearLayout area = app.column();
        private final LinearLayout list = app.column();
        private final List<OpinionFields> options = new ArrayList<>();
        private final TextView addButton;

        OpinionEditor(JSONArray existing) {
            area.addView(app.heading("Phương án", 23));
            app.paragraph(area, "Cử tri chọn một phương án. Bạn có thể sửa mẫu biểu quyết thành câu hỏi với các lựa chọn riêng.");
            area.addView(list);
            addButton = app.action("Thêm phương án", false, () -> addOption(null, ""));
            area.addView(addButton);
            app.content.addView(area);
            if (existing == null) {
                for (String name : POLL_PRESET) addOption(null, name);
            } else {
                for (int i = 0; i < existing.length(); i++) addOption(existing.optJSONObject(i), "");
            }
        }

        void addOption(JSONObject original, String preset) {
            if (options.size() >= 20) return;
            LinearLayout card = app.panel(CARD, RULE, 12);
            EditText name = app.field(card, "Tên phương án", "", TEXT);
            EditText description = app.field(card, "Giải thích (tùy chọn)", "", MULTILINE);
            name.setText(original == null ? preset : original.optString("name"));
            if (original != null) description.setText(original.optString("description"));
            OpinionFields option = new OpinionFields(original == null ? null : original.optString("id"), name, description);
            options.add(option);
            card.addView(app.action("Bỏ phương án", false, () -> {
                if (options.size() <= 2) {
                    app.dialog("Cần ít nhất hai phương án", "Hãy sửa tên phương án hoặc thêm một phương án mới.");
                    return;
                }
                options.remove(option);
                list.removeView(card);
                addButton.setEnabled(true);
            }));
            LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(-1, -2);
            params.bottomMargin = app.dp(7);
            list.addView(card, params);
            addButton.setEnabled(options.size() < 20);
        }

        boolean valid() {
            Set<String> names = new LinkedHashSet<>();
            for (OpinionFields option : options) {
                if (!filled(option.name(), "Nhập tên phương án.")) return false;
                if (!names.add(MainActivity.string(option.name()).toLowerCase(Locale.ROOT))) {
                    option.name().setError("Mỗi phương án cần có tên riêng.");
                    return false;
                }
            }
            return true;
        }

        JSONArray payload() throws JSONException {
            JSONArray listed = new JSONArray();
            for (OpinionFields option : options) {
                JSONObject choice = new JSONObject().put("name", MainActivity.string(option.name()))
                        .put("description", MainActivity.string(option.description()));
                if (option.id() != null) choice.put("id", option.id());
                listed.put(choice);
            }
            return listed;
        }
    }

    private record OpinionFields(String id, EditText name, EditText description) {}

    private record PositionFields(String id, EditText title) {}

    private static final class CandidateFields {
        final String id;
        final EditText name;
        final EditText affiliation;
        final EditText bio;
        final EditText experience;
        final EditText platform;
        final PortraitField portrait;
        final CheckBox useProfilePhoto;
        String voterId;
        String positionId = "";
        TextView positionButton;
        CandidateContact contact;

        CandidateFields(String id, EditText name, EditText affiliation, EditText bio,
                        EditText experience, EditText platform, PortraitField portrait, CheckBox useProfilePhoto) {
            this.id = id;
            this.name = name;
            this.affiliation = affiliation;
            this.bio = bio;
            this.experience = experience;
            this.platform = platform;
            this.portrait = portrait;
            this.useProfilePhoto = useProfilePhoto;
        }
    }

    private static final class CandidateContact {
        private final EditText email;
        private final EditText phone;

        CandidateContact(MainActivity app, LinearLayout into, JSONObject profile) {
            email = app.privateField(into, "Email liên hệ", "", EMAIL);
            phone = app.privateField(into, "Điện thoại liên hệ", "", InputType.TYPE_CLASS_PHONE);
            email.setText(VoterDetailsForm.value(profile, "contact_email"));
            phone.setText(VoterDetailsForm.value(profile, "contact_phone"));
        }

        boolean valid() {
            String address = MainActivity.string(email);
            if (address.isEmpty() || android.util.Patterns.EMAIL_ADDRESS.matcher(address).matches()) return true;
            email.setError("Nhập địa chỉ email hợp lệ.");
            return false;
        }

        void addTo(JSONObject candidate) throws JSONException {
            String address = MainActivity.string(email);
            String number = MainActivity.string(phone);
            candidate.put("contact_email", address.isEmpty() ? JSONObject.NULL : address);
            candidate.put("contact_phone", number.isEmpty() ? JSONObject.NULL : number);
        }
    }
}
