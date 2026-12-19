package vn.securevote;

import android.app.AlertDialog;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.ActivityNotFoundException;
import android.content.Intent;
import android.content.res.ColorStateList;
import android.graphics.Bitmap;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.RippleDrawable;
import android.graphics.drawable.StateListDrawable;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.CancellationSignal;
import android.os.Handler;
import android.os.Looper;
import android.text.Editable;
import android.text.InputType;
import android.text.TextWatcher;
import android.text.TextUtils;
import android.util.LruCache;
import android.view.Gravity;
import android.view.View;
import android.view.WindowManager;
import android.widget.ArrayAdapter;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.RadioButton;
import android.widget.RadioGroup;
import android.widget.ScrollView;
import android.widget.Spinner;
import android.widget.TextView;

import org.json.JSONArray;
import org.json.JSONObject;

import java.time.Instant;
import java.time.ZoneId;
import java.time.format.DateTimeFormatter;
import java.util.ArrayList;
import java.util.Collections;
import java.util.LinkedHashSet;
import java.util.Locale;
import java.util.Set;
import java.util.List;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.function.Consumer;

import vn.securevote.data.BallotDefinition;
import vn.securevote.data.Portraits;
import vn.securevote.data.VoteRepository;
import vn.securevote.security.DeviceAuthenticator;

import static vn.securevote.Design.*;

public final class MainActivity extends ScreenActivity {
    private static final int PICK_PORTRAIT = 101;
    private static final int EMAIL = InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_EMAIL_ADDRESS;
    private static final int PASSWORD = InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_PASSWORD;
    private static final int TEXT = InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_CAP_SENTENCES;
    private static final int LONG_TEXT = TEXT | InputType.TYPE_TEXT_FLAG_MULTI_LINE;
    private static final DateTimeFormatter DATE = DateTimeFormatter.ofPattern("HH:mm · dd/MM/yyyy",
            Locale.forLanguageTag("vi-VN")).withZone(ZoneId.of("Asia/Ho_Chi_Minh"));
    private static final String[] SUPPORT_CODES = {"eligibility", "device", "accessibility", "ballot", "other"};
    private static final String[] SUPPORT_LABELS = {"Quyền bầu cử", "Thiết bị và sinh trắc học",
            "Khả năng tiếp cận", "Phiếu và biên nhận", "Vấn đề khác"};

    private final ExecutorService executor = Executors.newSingleThreadExecutor();
    private final ExecutorService portraitExecutor = Executors.newFixedThreadPool(2);
    private final Handler sessionTimer = new Handler(Looper.getMainLooper());
    private final Runnable checkIdle = this::scheduleSessionCheck;
    private final LruCache<String, Bitmap> candidatePortraits = new LruCache<>(8 * 1024 * 1024) {
        @Override protected int sizeOf(String key, Bitmap value) {
            return value.getByteCount();
        }
    };
    private VoteRepository repository;
    private JSONObject user;
    private JSONArray elections = new JSONArray();
    private boolean electionsLoaded;
    private JSONObject detail;
    private Runnable back;
    private CancellationSignal biometric;
    private AlertDialog activeDialog;
    private int operationEpoch;
    private String sessionNotice;
    private PortraitSelection onPortraitSelected;
    private boolean running;
    private boolean biometricRunning;
    private String connectionError;
    private String emailHint = "";
    private String electionFilter = "all";
    private volatile boolean stopped;

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        if (Build.VERSION.SDK_INT >= 30) {
            getWindow().setDecorFitsSystemWindows(false);
        } else {
            View decor = getWindow().getDecorView();
            decor.setSystemUiVisibility(decor.getSystemUiVisibility() | View.SYSTEM_UI_FLAG_LAYOUT_STABLE
                    | View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN | View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION);
        }
        repository = new VoteRepository(this, BuildConfig.API_BASE_URL);
        try {
            emailHint = repository.lastEmail();
        } catch (Exception ignored) {
            // An unreadable saved address does not prevent signing in.
        }
        renderWelcome();
    }

    @Override protected void onDestroy() {
        stopped = true;
        sessionTimer.removeCallbacks(checkIdle);
        if (activeDialog != null) activeDialog.dismiss();
        if (biometric != null) biometric.cancel();
        executor.shutdownNow();
        portraitExecutor.shutdownNow();
        super.onDestroy();
    }

    @Override public void onBackPressed() {
        if (running || biometricRunning) return;
        if (!recordInteraction()) return;
        if (back != null) back.run();
        else super.onBackPressed();
    }

    @Override protected void onResume() {
        super.onResume();
        scheduleSessionCheck();
    }

    @Override public void onUserInteraction() {
        super.onUserInteraction();
        recordInteraction();
    }

    @Override void clickable(View view, int fill, int radius, int stroke, Runnable click) {
        super.clickable(view, fill, radius, stroke, () -> {
            if (recordInteraction()) click.run();
        });
    }

    @Override EditText field(LinearLayout into, String title, String hint, int inputType) {
        EditText input = super.field(into, title, hint, inputType);
        input.addTextChangedListener(new TextWatcher() {
            @Override public void beforeTextChanged(CharSequence text, int start, int count, int after) {}
            @Override public void onTextChanged(CharSequence text, int start, int before, int count) {
                if (input.hasFocus()) recordInteraction();
            }
            @Override public void afterTextChanged(Editable text) {}
        });
        return input;
    }

    boolean recordInteraction() {
        if (user == null) return true;
        repository.recordInteraction();
        return scheduleSessionCheck();
    }

    private boolean scheduleSessionCheck() {
        sessionTimer.removeCallbacks(checkIdle);
        if (user == null || stopped) return true;
        long remaining = repository.remainingSessionMillis();
        if (remaining == 0) {
            endSession(true);
            return false;
        }
        sessionTimer.postDelayed(checkIdle, remaining);
        return true;
    }

    void screen(String title, Runnable onBack) {
        screen(title, onBack, title);
    }

    private void screen(String title, Runnable onBack, String screenKey) {
        back = onBack;
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_SECURE);
        startScreen(title, onBack, screenKey);
    }

    private void tabs(String selected) {
        navigation(selected, this::refresh, this::renderReceipts, this::renderAccount);
    }

    private void renderWelcome() {
        screen(null, null, "welcome");
        space(content, 28);
        content.addView(heading("Bầu chọn", 44));
        space(content, 6);
        paragraph(content, "Đăng nhập để xem đợt bầu, bỏ phiếu và kiểm tra biên nhận.");
        if (sessionNotice != null) {
            space(content, 12);
            notice(content, "lock", "Phiên đăng nhập đã kết thúc", sessionNotice, GREEN, MINT);
        }
        space(content, 26);
        content.addView(action("Đăng nhập", true, () -> renderLogin(this::renderWelcome)));
        space(content, 9);
        content.addView(action("Đăng ký tài khoản", false, this::renderRegister));
        space(content, 15);
        LinearLayout help = panel(CARD, RULE, 6);
        help.addView(menuItem("key", "Kích hoạt hoặc đổi máy", () -> renderDeviceChange(this::renderWelcome)));
        divider(help, RULE);
        help.addView(menuItem("help", "Hỗ trợ", () -> renderSupport(null, this::renderWelcome)));
        content.addView(help);
    }

    private void renderHome() {
        if (user == null) {
            renderWelcome();
            return;
        }
        screen(null, null, "elections");
        toolbar.removeAllViews();
        toolbar.addView(homeAccount(), new LinearLayout.LayoutParams(0, -2, 1));
        LinearLayout help = row();
        help.setGravity(Gravity.CENTER);
        help.addView(new Design.Mark(this, "help", FOREST), new LinearLayout.LayoutParams(dp(22), dp(22)));
        help.setContentDescription("Hỗ trợ cử tri");
        clickable(help, CARD, 24, RULE, () -> renderSupport(null, this::renderHome));
        toolbar.addView(help, new LinearLayout.LayoutParams(dp(48), dp(48)));

        LinearLayout header = column();
        header.setPadding(dp(20), dp(5), dp(20), dp(10));
        header.addView(homeOverview());
        space(header, 12);
        header.addView(heading("Các đợt bầu", 27));
        space(header, 8);

        RadioGroup filters = new RadioGroup(this);
        filters.setOrientation(RadioGroup.HORIZONTAL);
        filter(filters, "all", "Tất cả");
        filter(filters, "open", "Đang mở");
        filter(filters, "closed", "Đã đóng");
        filters.setOnCheckedChangeListener((group, id) -> {
            RadioButton selected = group.findViewById(id);
            if (selected == null) return;
            electionFilter = (String) selected.getTag();
            renderElectionList();
            scroll.scrollTo(0, 0);
        });
        header.addView(filters, new LinearLayout.LayoutParams(-1, -2));
        root.addView(header, root.indexOfChild(scroll), new LinearLayout.LayoutParams(-1, -2));
        content.setPadding(dp(20), dp(6), dp(20), dp(26));

        renderElectionList();
        tabs("vote");
    }

    private LinearLayout homeAccount() {
        String name = accountName();
        String role = accountRole();
        LinearLayout account = row();
        account.setMinimumHeight(dp(48));
        account.setPadding(0, 0, dp(8), 0);
        account.addView(new PortraitField.Avatar(this, initials(name)),
                new LinearLayout.LayoutParams(dp(43), dp(43)));

        LinearLayout identity = column();
        identity.setPadding(dp(10), 0, dp(5), 0);
        identity.setImportantForAccessibility(View.IMPORTANT_FOR_ACCESSIBILITY_NO_HIDE_DESCENDANTS);
        TextView displayName = label(name, 17, INK, MEDIUM);
        displayName.setMaxLines(1);
        displayName.setEllipsize(TextUtils.TruncateAt.END);
        identity.addView(displayName);
        identity.addView(label(role, 13, GREEN, MEDIUM));
        account.addView(identity, new LinearLayout.LayoutParams(0, -2, 1));
        account.addView(new Design.Mark(this, "chevron", GREEN), new LinearLayout.LayoutParams(dp(18), dp(18)));
        account.setContentDescription("Xem tài khoản " + name + ", " + role);
        clickable(account, Color.TRANSPARENT, 12, 0, this::renderAccount);
        return account;
    }

    private LinearLayout homeOverview() {
        boolean admin = "admin".equals(user.optString("role"));
        int open = 0;
        int complete = 0;
        for (int index = 0; index < elections.length(); index++) {
            JSONObject election = elections.optJSONObject(index);
            if (election == null) continue;
            boolean isOpen = "open".equals(election.optString("status"));
            if (admin) {
                if (isOpen) open++;
                if ("published".equals(election.optString("status"))) complete++;
            } else if (election.optBoolean("vote_submitted")) {
                complete++;
            } else if (isOpen && hasVotingRight(eligibility(election))) {
                open++;
            }
        }

        LinearLayout overview = row();
        overview.setGravity(Gravity.TOP);
        overview.addView(homeMetric(admin ? "Đợt đang mở" : "Có thể bỏ phiếu", open, "vote", MINT),
                new LinearLayout.LayoutParams(0, -2, 1));
        LinearLayout.LayoutParams completed = new LinearLayout.LayoutParams(0, -2, 1);
        completed.setMarginStart(dp(8));
        overview.addView(homeMetric(admin ? "Đã công bố" : "Đã gửi phiếu", complete, "check", CARD), completed);
        return overview;
    }

    private LinearLayout homeMetric(String title, int count, String icon, int fill) {
        LinearLayout card = panel(fill, RULE, 11);
        card.setMinimumHeight(dp(72));
        LinearLayout caption = row();
        caption.addView(new Design.Mark(this, icon, GREEN), new LinearLayout.LayoutParams(dp(17), dp(17)));
        TextView titleView = label(title, 13, FOREST, MEDIUM);
        titleView.setPadding(dp(6), 0, 0, 0);
        caption.addView(titleView, new LinearLayout.LayoutParams(0, -2, 1));
        card.addView(caption);
        boolean current = electionsLoaded && connectionError == null;
        String value = current ? count + " đợt" : "—";
        card.addView(label(value, 20, INK, MEDIUM));
        card.setContentDescription(title + ", " + (current ? value : "chưa cập nhật"));
        card.setImportantForAccessibility(View.IMPORTANT_FOR_ACCESSIBILITY_YES);
        caption.setImportantForAccessibility(View.IMPORTANT_FOR_ACCESSIBILITY_NO_HIDE_DESCENDANTS);
        card.getChildAt(1).setImportantForAccessibility(View.IMPORTANT_FOR_ACCESSIBILITY_NO);
        return card;
    }

    private void renderElectionList() {
        content.removeAllViews();
        if (connectionError != null) {
            notice(content, "help", "Chưa kết nối được máy chủ", connectionError, WINE, ROSE);
            space(content, 8);
            content.addView(action("Tải lại", false, this::refresh));
            space(content, 12);
        }

        int found = 0;
        for (int index = 0; index < elections.length(); index++) {
            JSONObject election = elections.optJSONObject(index);
            if (election == null || !matches(election)) continue;
            electionCard(election);
            space(content, 9);
            found++;
        }
        if (found == 0 && connectionError == null) {
            String title = !electionsLoaded ? "Đang tải danh sách đợt bầu" : switch (electionFilter) {
                case "open" -> "Không có đợt bầu đang mở";
                case "closed" -> "Không có đợt bầu đã đóng";
                default -> "Chưa có đợt bầu nào";
            };
            LinearLayout empty = panel(MINT, 0, 15);
            empty.addView(label(title, 16, FOREST, MEDIUM));
            content.addView(empty);
        }
    }

    private void refresh() {
        work(repository::elections, data -> {
            elections = data;
            electionsLoaded = true;
            connectionError = null;
            renderHome();
        }, error -> {
            connectionError = error;
            renderHome();
        });
    }

    private boolean matches(JSONObject election) {
        String status = election.optString("status");
        return "all".equals(electionFilter) || electionFilter.equals(status)
                || ("closed".equals(electionFilter) && "published".equals(status));
    }

    private void filter(RadioGroup filters, String key, String name) {
        int[] checked = {android.R.attr.state_checked};
        StateListDrawable surface = new StateListDrawable();
        surface.addState(checked, shape(GREEN, 13, 0));
        surface.addState(new int[0], shape(CARD, 13, RULE));

        RadioButton chip = new RadioButton(this);
        chip.setId(View.generateViewId());
        chip.setTag(key);
        chip.setButtonDrawable(null);
        chip.setBackground(new RippleDrawable(ColorStateList.valueOf(0x3386bfa6), surface, shape(WHITE, 13, 0)));
        chip.setText(name);
        chip.setTextSize(14);
        chip.setTypeface(MEDIUM);
        chip.setTextColor(new ColorStateList(new int[][]{checked, new int[0]}, new int[]{WHITE, MUTED}));
        chip.setGravity(Gravity.CENTER);
        chip.setMinimumHeight(dp(48));
        chip.setPadding(dp(4), dp(6), dp(4), dp(6));
        RadioGroup.LayoutParams position = new RadioGroup.LayoutParams(0, -2, 1);
        if (filters.getChildCount() > 0) position.setMarginStart(dp(8));
        filters.addView(chip, position);
        if (key.equals(electionFilter)) filters.check(chip.getId());
    }

    private void electionCard(JSONObject election) {
        LinearLayout card = panel(CARD, RULE, 14);
        LinearLayout line = row();
        line.setGravity(Gravity.TOP);
        LinearLayout mark = row();
        mark.setGravity(Gravity.CENTER);
        mark.setBackground(shape(MINT, 13, 0));
        mark.addView(new Design.Mark(this, "vote", GREEN), new LinearLayout.LayoutParams(dp(22), dp(22)));
        line.addView(mark, new LinearLayout.LayoutParams(dp(42), dp(42)));
        LinearLayout words = column();
        words.setPadding(dp(12), 0, dp(8), 0);
        String stage = statusLabel(election);
        String timing = timeLabel(election);
        String rights = homeVotingStatus(election);
        words.addView(label(stage, 12, GREEN, MEDIUM));
        words.addView(label(election.optString("title"), 19, INK, SERIF));
        words.addView(label(timing, 13, MUTED, Typeface.DEFAULT));
        if (!rights.isEmpty()) {
            boolean approved = election.optBoolean("vote_submitted") || hasVotingRight(eligibility(election));
            TextView badge = label(rights, 12, approved ? FOREST : MUTED, MEDIUM);
            badge.setPadding(dp(8), dp(3), dp(8), dp(3));
            badge.setBackground(shape(approved ? MINT : PAPER, 8, 0));
            LinearLayout.LayoutParams badgePosition = new LinearLayout.LayoutParams(-2, -2);
            badgePosition.topMargin = dp(5);
            words.addView(badge, badgePosition);
        }
        line.addView(words, new LinearLayout.LayoutParams(0, -2, 1));
        Design.Mark arrow = new Design.Mark(this, "chevron", GREEN);
        line.addView(arrow, new LinearLayout.LayoutParams(dp(24), dp(26)));
        card.addView(line);
        clickable(card, CARD, 17, RULE, () -> openElection(election.optString("id")));
        card.setContentDescription(stage + ", " + election.optString("title") + ", " + timing
                + (rights.isEmpty() ? "" : ", " + rights));
        content.addView(card);
    }

    private void openElection(String electionId) {
        work(() -> repository.election(electionId), election -> {
            clearCandidatePortraits();
            detail = election;
            renderElection();
        });
    }

    private void renderElection() {
        if (user == null || detail == null) {
            renderHome();
            return;
        }
        JSONObject election = detail;
        String electionId = election.optString("id");
        screen("Thông tin đợt bầu", this::refresh);
        content.addView(label(statusLabel(election), 13, GREEN, MEDIUM));
        content.addView(heading(election.optString("title"), 32));
        space(content, 7);
        paragraph(content, election.optString("description"));
        space(content, 14);
        notice(content, "calendar", "Thời gian bỏ phiếu (GMT+7)",
                date(election.opt("opens_at")) + " đến " + date(election.opt("closes_at")), GREEN, MINT);
        space(content, 16);
        JSONObject receipt = localReceipt(electionId);
        boolean pending = hasPendingVote(electionId);
        if (receipt != null) {
            receiptPanel(content, receipt, election.optString("title"));
            space(content, 15);
        }
        if (receipt == null && election.optBoolean("vote_submitted")) {
            notice(content, "check", "Phiếu đã được tiếp nhận",
                    "Tài khoản đã sử dụng quyền bầu. Bạn có thể tra cứu nếu còn giữ mã biên nhận.", GREEN, MINT);
            space(content, 14);
        } else if (pending) {
            boolean open = "open".equals(election.optString("status"));
            notice(content, "receipt", "Đang chờ xác nhận", open
                    ? "Bạn có thể thử gửi lại phiếu đã xác nhận."
                    : "Cập nhật trạng thái để kiểm tra phiếu đã tới trước giờ đóng.", WINE, ROSE);
            if (open) {
                space(content, 8);
                content.addView(action("Thử gửi lại", true, () -> confirmVote(election, true,
                        () -> repository.prepareRetry(electionId))));
            }
            space(content, 14);
        } else if (receipt == null && "open".equals(election.optString("status"))) {
            ballotEntry(election);
            space(content, 14);
        }

        BallotDefinition ballot = new BallotDefinition(election);
        for (BallotDefinition.Contest contest : ballot.contests) {
            if (contest.candidates().isEmpty()) continue;
            content.addView(heading(contest.title(), 24));
            if (ballot.multiple()) paragraph(content, ballot.instructions(contest));
            space(content, 8);
            for (JSONObject candidate : contest.candidates()) {
                content.addView(ballot.opinion() ? opinionCard(candidate, false, null)
                        : candidateCard(electionId, candidate, false, null));
                space(content, 9);
            }
        }
        if ("published".equals(election.optString("status"))) {
            renderResults(election);
        } else if ("closed".equals(election.optString("status"))) {
            notice(content, "vote", "Đang chờ công bố", "Kết quả sẽ xuất hiện tại đây sau khi ban tổ chức công bố.",
                    GREEN, MINT);
        }
        if (!"published".equals(election.optString("status"))) {
            space(content, 9);
            content.addView(action("Cập nhật trạng thái đợt bầu", false, () -> openElection(electionId)));
        }
        space(content, 9);
        content.addView(action("Hỗ trợ đợt bầu", false, () -> renderSupport(electionId, this::renderElection)));
    }

    private LinearLayout opinionCard(JSONObject option, boolean selected, Runnable select) {
        LinearLayout card = panel(selected ? MINT : CARD, selected ? GREEN : RULE, 15);
        LinearLayout line = row();
        String name = option.optString("name");
        line.addView(label(name, 19, INK, MEDIUM), new LinearLayout.LayoutParams(0, -2, 1));
        if (select != null) {
            LinearLayout marker = row();
            marker.setGravity(Gravity.CENTER);
            marker.setBackground(shape(selected ? GREEN : CARD, 14, selected ? 0 : RULE));
            if (selected) marker.addView(new Design.Mark(this, "check", WHITE),
                    new LinearLayout.LayoutParams(dp(17), dp(17)));
            line.addView(marker, new LinearLayout.LayoutParams(dp(28), dp(28)));
            clickable(card, selected ? MINT : CARD, 17, selected ? GREEN : RULE, select);
            card.setSelected(selected);
        }
        card.addView(line);
        String description = option.optString("description", "");
        if (!description.trim().isEmpty()) {
            space(card, 5);
            paragraph(card, description);
        }
        return card;
    }

    private void ballotEntry(JSONObject election) {
        String eligibility = eligibility(election);
        if (hasVotingRight(eligibility)) {
            content.addView(action("Mở phiếu bầu", true, () -> renderBallot(election, Collections.emptySet(), false, 0)));
        } else {
            String reason = election.optString("eligibility_reason", "");
            JSONObject object = election.optJSONObject("eligibility");
            if (object != null) reason = object.optString("reason", reason);
            String title = "ineligible".equals(eligibility) ? "Chưa đủ điều kiện" : "Đang chờ xác minh quyền bầu";
            notice(content, "shield", title, reason.trim().isEmpty() || "null".equals(reason)
                    ? "Ban tổ chức xác minh quyền bầu theo danh sách cử tri của đợt bầu này." : reason, WINE, ROSE);
        }
    }

    private boolean hasVotingRight(String eligibility) {
        return "approved".equals(eligibility) || "eligible".equals(eligibility);
    }

    private String eligibility(JSONObject election) {
        JSONObject object = election.optJSONObject("eligibility");
        return object == null ? election.optString("eligibility")
                : object.optString("status", object.optString("eligibility"));
    }

    private LinearLayout candidateCard(String electionId, JSONObject candidate, boolean selected, Runnable select) {
        LinearLayout card = panel(selected ? MINT : CARD, selected ? GREEN : RULE, 13);
        LinearLayout identifiers = row();
        String name = candidate.optString("name");
        PortraitField.Avatar avatar = new PortraitField.Avatar(this, candidate.optString("initials", initials(name)));
        identifiers.addView(avatar, new LinearLayout.LayoutParams(dp(52), dp(52)));
        if (candidate.optBoolean("has_portrait")) {
            candidatePortrait(electionId, candidate.optString("id"), avatar::show);
        }
        LinearLayout titles = column();
        titles.setPadding(dp(10), 0, dp(6), 0);
        titles.addView(label(name, 19, INK, SERIF));
        String affiliation = candidate.optString("affiliation");
        if (!affiliation.trim().isEmpty()) titles.addView(label(affiliation, 13, MUTED, MEDIUM));
        identifiers.addView(titles, new LinearLayout.LayoutParams(0, -2, 1));
        if (select != null) {
            LinearLayout marker = row();
            marker.setGravity(Gravity.CENTER);
            marker.setBackground(shape(selected ? GREEN : CARD, 8, selected ? 0 : RULE));
            if (selected) marker.addView(new Design.Mark(this, "check", WHITE),
                    new LinearLayout.LayoutParams(dp(18), dp(18)));
            identifiers.addView(marker, new LinearLayout.LayoutParams(dp(27), dp(27)));
            clickable(card, selected ? MINT : CARD, 17, selected ? GREEN : RULE, select);
            card.setSelected(selected);
            card.setContentDescription(name + (affiliation.trim().isEmpty() ? "" : ", " + affiliation)
                    + (selected ? ", đã chọn" : ", chọn ứng viên"));
        }
        card.addView(identifiers);
        String description = candidate.optString("description");
        if (!description.trim().isEmpty()) {
            space(card, 6);
            paragraph(card, description);
        }
        if (select == null) {
            candidateDetail(card, "Kinh nghiệm", candidate.optString("experience"));
            candidateDetail(card, "Chương trình hành động", candidate.optString("platform"));
        }
        return card;
    }

    private void candidateDetail(LinearLayout into, String title, String value) {
        if (value.trim().isEmpty() || "null".equals(value)) return;
        space(into, 8);
        into.addView(label(title, 13, GREEN, MEDIUM));
        paragraph(into, value);
    }

    private String initials(String name) {
        StringBuilder initials = new StringBuilder();
        for (String part : name.trim().split("\\s+")) {
            if (!part.trim().isEmpty() && initials.length() < 2) initials.append(part.substring(0, 1));
        }
        return initials.toString();
    }

    private void renderBallot(JSONObject election, Set<String> selected, boolean blank, int offset) {
        BallotDefinition ballot = new BallotDefinition(election);
        screen("Phiếu bầu", this::renderElection);
        LinearLayout banner = panel(FOREST, 0, 16);
        TextView ballotTitle = heading("Lá phiếu của bạn", 28);
        ballotTitle.setTextColor(WHITE);
        banner.addView(ballotTitle);
        space(banner, 5);
        banner.addView(label(election.optString("title"), 15, MINT, MEDIUM));
        content.addView(banner);
        space(content, 13);
        if (ballot.maxSelections() == 0) {
            notice(content, "help", "Chưa tải được nội dung lá phiếu", "Hãy tải lại thông tin đợt bầu.", WINE, ROSE);
            content.addView(action("Tải lại đợt bầu", true, () -> openElection(election.optString("id"))));
            return;
        }

        String electionId = election.optString("id");
        for (BallotDefinition.Contest contest : ballot.contests) {
            LinearLayout header = panel(MINT, 0, 12);
            header.addView(heading(contest.title(), 22));
            int count = contest.selectedCount(selected);
            header.addView(label(ballot.instructions(contest), 14, FOREST, MEDIUM));
            if (!ballot.opinion() && !ballot.ranked()) {
                header.addView(label("Đã chọn " + count + "/" + contest.seats(), 13, GREEN, MEDIUM));
            }
            content.addView(header);
            space(content, 8);
            if (ballot.ranked() && !selected.isEmpty()) {
                renderRankedChoices(election, contest, selected);
                if (selected.size() < contest.seats()) content.addView(heading("Thêm ứng viên vào thứ tự", 19));
            }
            for (JSONObject candidate : contest.candidates()) {
                String id = candidate.optString("id");
                if (ballot.ranked() && selected.contains(id)) continue;
                Runnable choose = () -> toggleBallotChoice(election, contest, selected, id);
                content.addView(ballot.opinion() ? opinionCard(candidate, selected.contains(id), choose)
                        : candidateCard(electionId, candidate, selected.contains(id), choose));
                space(content, 8);
            }
            space(content, 7);
        }
        TextView abstain = action(blank ? "✓  Đã chọn phiếu trắng" : "Chọn phiếu trắng", false, () -> {
            if (selected.isEmpty()) {
                renderBallot(election, Collections.emptySet(), !blank, scroll.getScrollY());
            } else {
                confirm("Chọn phiếu trắng?", "Các lựa chọn hiện tại sẽ được bỏ chọn.", "Chọn phiếu trắng",
                        () -> renderBallot(election, Collections.emptySet(), true, scroll.getScrollY()));
            }
        });
        abstain.setSelected(blank);
        content.addView(abstain);

        divider(root, RULE);
        LinearLayout footer = column();
        footer.setBackgroundColor(CARD);
        footer.setPadding(dp(20), dp(8), dp(20), dp(10));
        String progress = blank ? "Phiếu trắng đã được chọn" : ballot.ranked()
                ? "Đã xếp hạng " + selected.size() + "/" + ballot.maxSelections() + " ứng viên"
                : "Đã chọn " + selected.size() + "/" + ballot.maxSelections() + (ballot.opinion() ? " phương án" : " ứng viên");
        footer.addView(label(progress, 13, MUTED, MEDIUM));
        space(footer, 5);
        TextView review = action("Xem lại lá phiếu", true, () -> reviewBallot(election, ballot, selected, blank));
        boolean ready = blank || !selected.isEmpty();
        review.setEnabled(ready);
        review.setAlpha(ready ? 1f : .55f);
        footer.addView(review);
        root.addView(footer);
        ScrollView ballotScroll = scroll;
        ballotScroll.post(() -> ballotScroll.scrollTo(0, offset));
    }

    private void renderRankedChoices(JSONObject election, BallotDefinition.Contest contest, Set<String> selected) {
        List<String> ranking = new ArrayList<>(selected);
        for (int i = 0; i < ranking.size(); i++) {
            int rank = i;
            String id = ranking.get(i);
            JSONObject candidate = candidateById(election, id);
            if (candidate == null) continue;
            String name = candidate.optString("name");
            LinearLayout card = panel(MINT, GREEN, 12);
            card.addView(label((rank + 1) + "  ·  " + name, 18, FOREST, MEDIUM));
            space(card, 6);
            LinearLayout controls = row();
            if (rank > 0) addRankControl(controls, "Lên", name,
                    () -> moveRank(election, ranking, rank, rank - 1));
            if (rank + 1 < ranking.size()) addRankControl(controls, "Xuống", name,
                    () -> moveRank(election, ranking, rank, rank + 1));
            addRankControl(controls, "Bỏ", name, () -> toggleBallotChoice(election, contest, selected, id));
            card.addView(controls);
            content.addView(card);
            space(content, 8);
        }
    }

    private void addRankControl(LinearLayout controls, String title, String name, Runnable run) {
        TextView button = action(title, false, run);
        button.setContentDescription(title + " · " + name);
        LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(0, -2, 1);
        params.setMargins(0, 0, dp(4), 0);
        controls.addView(button, params);
    }

    private void moveRank(JSONObject election, List<String> ranking, int from, int to) {
        List<String> changed = new ArrayList<>(ranking);
        Collections.swap(changed, from, to);
        renderBallot(election, new LinkedHashSet<>(changed), false, scroll.getScrollY());
    }

    private void toggleBallotChoice(JSONObject election, BallotDefinition.Contest contest,
                                    Set<String> selected, String candidateId) {
        Set<String> changed = new LinkedHashSet<>(selected);
        if (changed.remove(candidateId)) {
            renderBallot(election, changed, false, scroll.getScrollY());
            return;
        }
        if (contest.seats() == 1) {
            for (JSONObject candidate : contest.candidates()) changed.remove(candidate.optString("id"));
        } else if (contest.selectedCount(selected) >= contest.seats()) {
            dialog("Đã đủ " + contest.seats() + " lựa chọn", "Bỏ chọn một ứng viên nếu bạn muốn đổi lựa chọn.");
            return;
        }
        changed.add(candidateId);
        renderBallot(election, changed, false, scroll.getScrollY());
    }

    private void reviewBallot(JSONObject election, BallotDefinition ballot, Set<String> selected, boolean blank) {
        Runnable edit = () -> renderBallot(election, selected, blank, 0);
        screen("Kiểm tra phiếu", edit);
        content.addView(heading("Xem lại lựa chọn", 32));
        paragraph(content, election.optString("title"));
        space(content, 14);
        if (blank) {
            notice(content, "vote", "Phiếu trắng", "Bạn đã chọn gửi phiếu trắng cho cả đợt bầu.", GREEN, MINT);
        } else if (ballot.ranked()) {
            LinearLayout summary = panel(CARD, RULE, 14);
            summary.addView(heading("Thứ tự ưu tiên", 22));
            int rank = 1;
            for (String id : selected) {
                JSONObject candidate = candidateById(election, id);
                if (candidate != null) {
                    space(summary, 6);
                    summary.addView(label(rank++ + "  ·  " + candidate.optString("name"), 16, FOREST, MEDIUM));
                }
            }
            content.addView(summary);
        } else {
            for (BallotDefinition.Contest contest : ballot.contests) {
                LinearLayout summary = panel(CARD, RULE, 14);
                summary.addView(heading(contest.title(), 22));
                boolean found = false;
                for (JSONObject candidate : contest.candidates()) {
                    if (selected.contains(candidate.optString("id"))) {
                        space(summary, 6);
                        summary.addView(label("✓  " + candidate.optString("name"), 16, FOREST, MEDIUM));
                        found = true;
                    }
                }
                if (!found) paragraph(summary, "Bỏ trống vị trí này");
                content.addView(summary);
                space(content, 9);
            }
        }
        space(content, 12);
        notice(content, "shield", "Bỏ phiếu kín", "Ứng dụng mã hóa toàn bộ lựa chọn trước khi gửi. Hãy kiểm tra kỹ từng mục.",
                GREEN, MINT);
        space(content, 16);
        Set<String> reviewed = new LinkedHashSet<>(selected);
        content.addView(action("Xác nhận và gửi phiếu", true,
                () -> confirmVote(election, false, () -> repository.prepareVote(election, reviewed))));
        space(content, 8);
        content.addView(action("Sửa lựa chọn", false, edit));
    }

    private JSONObject candidateById(JSONObject election, String selected) {
        JSONArray candidates = election.optJSONArray("candidates");
        if (selected == null || candidates == null) return null;
        for (int i = 0; i < candidates.length(); i++) {
            JSONObject candidate = candidates.optJSONObject(i);
            if (candidate != null && selected.equals(candidate.optString("id"))) return candidate;
        }
        return null;
    }

    private void confirmVote(JSONObject election, boolean retry, Operation<VoteRepository.VoteApproval> prepare) {
        String message = retry ? "Ứng dụng sẽ gửi lại lá phiếu đã lưu của đợt bầu này."
                : "Sau khi máy chủ tiếp nhận, lựa chọn của bạn sẽ được ghi nhận chính thức.";
        confirm(retry ? "Gửi lại lá phiếu?" : "Gửi lá phiếu này?",
                election.optString("title") + "\n\n" + message + " Hãy xác thực sinh trắc học để tiếp tục.",
                "Tiếp tục xác thực", () -> work(prepare, approval -> {
                    if (approval.completedResult != null) {
                        finishVote(election, approval.completedResult);
                        return;
                    }
                    showBiometric(callback -> repository.authenticateVote(this, approval, callback),
                            signature -> work(() -> repository.sendVote(approval, signature),
                                    result -> finishVote(election, result), this::voteError));
                }, this::voteError));
    }

    private void finishVote(JSONObject election, JSONObject result) {
        if ("already_submitted".equals(result.optString("status"))) {
            openElection(election.optString("id"));
        } else {
            renderAccepted(election, result);
        }
    }

    private void voteError(String error) {
        if (user != null) {
            renderElection();
            dialog("Chưa xác nhận được lần gửi này", error);
        }
    }

    private void renderAccepted(JSONObject election, JSONObject receipt) {
        screen("Biên nhận", this::refresh);
        content.addView(heading("Phiếu đã được tiếp nhận", 34));
        space(content, 12);
        receiptPanel(content, receipt, election.optString("title"));
        space(content, 15);
        content.addView(action("Về danh sách đợt bầu", true, this::refresh));
        space(content, 8);
        content.addView(action("Xem biên nhận của tôi", false, this::renderReceipts));
    }

    private void renderReceiptLookup(JSONObject election, JSONObject receipt) {
        screen("Tra cứu biên nhận", this::renderVerifyReceipt);
        content.addView(heading("Đã tìm thấy biên nhận", 32));
        space(content, 12);
        receiptPanel(content, receipt, election.optString("title"));
        space(content, 12);
        paragraph(content, "Thời điểm nhận phiếu được lưu trên điện thoại đã gửi phiếu.");
        space(content, 12);
        content.addView(action("Tra cứu mã khác", false, this::renderVerifyReceipt));
    }

    private void receiptPanel(LinearLayout into, JSONObject receipt, String title) {
        LinearLayout card = panel(MINT, 0, 15);
        LinearLayout top = row();
        top.addView(new Design.Mark(this, "check", GREEN), new LinearLayout.LayoutParams(dp(24), dp(24)));
        TextView status = label("Đã tiếp nhận", 14, GREEN, MEDIUM);
        status.setPadding(dp(7), 0, 0, 0);
        top.addView(status);
        card.addView(top);
        String electionTitle = receipt.optString("election_title", title);
        if (!electionTitle.trim().isEmpty()) card.addView(label(electionTitle, 20, INK, SERIF));
        String electionId = receipt.optString("election_id");
        if (!electionId.trim().isEmpty()) card.addView(label("Mã đợt bầu " + electionId, 13, MUTED, MEDIUM));
        if (!receipt.isNull("received_at")) {
            space(card, 8);
            card.addView(label("Tiếp nhận lúc " + date(receipt.opt("received_at")) + " (GMT+7)", 14, INK, MEDIUM));
        }
        String code = receipt.optString("receipt", receipt.optString("receipt_code"));
        if (!code.trim().isEmpty()) {
            space(card, 7);
            card.addView(label("Mã biên nhận", 13, MUTED, MEDIUM));
            TextView value = label(code, 18, INK, Typeface.MONOSPACE);
            value.setTextIsSelectable(true);
            value.setContentDescription("Mã biên nhận " + code);
            card.addView(value);
            card.addView(action("Sao chép mã", false, () -> {
                ClipboardManager clipboard = getSystemService(ClipboardManager.class);
                if (clipboard != null) {
                    clipboard.setPrimaryClip(ClipData.newPlainText("Mã biên nhận", code));
                    if (Build.VERSION.SDK_INT < 33) message("Đã sao chép mã biên nhận");
                }
            }));
        }
        into.addView(card);
    }

    private JSONObject localReceipt(String id) {
        try {
            return repository.localReceipt(id);
        } catch (Exception unreadable) {
            return null;
        }
    }

    private boolean hasPendingVote(String id) {
        try {
            return repository.hasPendingVote(id);
        } catch (Exception unreadable) {
            return false;
        }
    }

    private void renderReceipts() {
        if (user == null) {
            renderWelcome();
            return;
        }
        screen(null, null, "receipts");
        content.addView(heading("Biên nhận", 34));
        paragraph(content, "Giữ mã để kiểm tra phiếu đã vào hòm hoặc đối chiếu khi báo sự cố với ban bầu cử.");
        space(content, 13);
        int count = 0;
        for (int i = 0; i < elections.length(); i++) {
            JSONObject election = elections.optJSONObject(i);
            if (election == null) continue;
            JSONObject receipt = localReceipt(election.optString("id"));
            if (receipt != null) {
                receiptPanel(content, receipt, election.optString("title"));
                space(content, 9);
                count++;
            }
        }
        if (count == 0) {
            notice(content, "receipt", "Chưa có biên nhận trên thiết bị này",
                    "Bạn có thể tra cứu bằng mã biên nhận đã lưu.", GREEN, MINT);
            space(content, 10);
        }
        content.addView(action("Tra cứu mã biên nhận", true, this::renderVerifyReceipt));
        tabs("receipt");
    }

    private void renderVerifyReceipt() {
        screen("Tra cứu biên nhận", this::renderReceipts);
        content.addView(heading("Kiểm tra tiếp nhận", 32));
        space(content, 11);
        String[] titles = new String[elections.length()];
        for (int i = 0; i < titles.length; i++) titles[i] = elections.optJSONObject(i).optString("title");
        if (titles.length == 0) {
            notice(content, "help", "Chưa tải được danh sách đợt bầu", "Tải lại danh sách rồi thử tra cứu.", WINE, ROSE);
            space(content, 8);
            content.addView(action("Tải danh sách", true, () -> work(repository::elections, data -> {
                elections = data;
                electionsLoaded = true;
                connectionError = null;
                if (data.length() == 0) dialog("Chưa có đợt bầu", "Quay lại khi ban bầu cử đã tạo đợt bầu.");
                else renderVerifyReceipt();
            })));
            return;
        }
        Spinner election = choices(content, "Đợt bầu", titles);
        EditText code = field(content, "Mã biên nhận", "Ví dụ A7KM2-Q9X4T", InputType.TYPE_CLASS_TEXT);
        content.addView(action("Kiểm tra mã", true, () -> {
            if (string(code).trim().isEmpty()) {
                code.setError("Nhập mã biên nhận.");
                return;
            }
            JSONObject selected = elections.optJSONObject(election.getSelectedItemPosition());
            String receiptCode = string(code);
            hideKeyboard();
            work(() -> repository.verifyReceipt(selected.optString("id"), receiptCode), receipt -> {
                if ("accepted".equals(receipt.optString("status"))) {
                    renderReceiptLookup(selected, receipt);
                } else {
                    dialog("Chưa tìm thấy biên nhận", "Kiểm tra lại mã và đợt bầu đã chọn.");
                }
            });
        }));
    }

    private void renderResults(JSONObject election) {
        space(content, 13);
        content.addView(heading("Kết quả công bố", 24));
        JSONObject results = election.optJSONObject("results");
        if (results == null) return;
        int total = results.optInt("total", results.optInt("total_ballots"));
        paragraph(content, total + " phiếu tiếp nhận");
        if (results.has("published_at")) {
            paragraph(content, "Công bố lúc " + date(results.opt("published_at")) + " (GMT+7)");
        }
        space(content, 9);
        JSONObject ranked = results.optJSONObject("ranked");
        if (ranked != null) {
            renderRankedResults(election, ranked);
            resultRow("Phiếu trắng", results.optInt("blank_ballots"), total);
            int invalid = results.optInt("invalid_ballots");
            if (invalid > 0) resultRow("Phiếu không hợp lệ", invalid, total);
            return;
        }
        JSONArray contests = results.optJSONArray("contests");
        if (contests != null) {
            for (int index = 0; index < contests.length(); index++) {
                JSONObject contest = contests.optJSONObject(index);
                if (contest != null) renderContestResults(election, contest, results.optInt("valid_ballots"));
            }
            resultRow("Phiếu trắng cả đợt", results.optInt("blank_ballots"), total);
            int invalid = results.optInt("invalid_ballots");
            if (invalid > 0) resultRow("Phiếu không hợp lệ", invalid, total);
            return;
        }
        JSONArray counts = results.optJSONArray("candidates");
        if (counts == null) counts = results.optJSONArray("counts");
        boolean opinion = results.has("response_ballots");
        int responses = results.optInt("response_ballots");
        if (opinion) {
            content.addView(heading("Phân bố ý kiến", 22));
            paragraph(content, responses + " phiếu có lựa chọn");
        }
        if (counts != null) for (int i = 0; i < counts.length(); i++) {
            JSONObject count = counts.optJSONObject(i);
            if (count == null) continue;
            JSONObject candidate = candidateById(election, count.optString("candidate_id", count.optString("id")));
            String name = candidate == null ? count.optString("name", "Ứng viên") : candidate.optString("name");
            int votes = count.optInt("votes", count.optInt("count"));
            resultRow(name, votes, opinion ? responses : total, opinion);
        }
        resultRow("Phiếu trắng", results.optInt("blank", results.optInt("blank_ballots")), total);
        int invalid = results.optInt("invalid", results.optInt("invalid_ballots"));
        if (invalid > 0) resultRow("Phiếu không hợp lệ", invalid, total);
    }

    private void renderRankedResults(JSONObject election, JSONObject ranked) {
        JSONArray countsByRound = ranked.optJSONArray("rounds");
        if (countsByRound == null) return;
        switch (ranked.optString("status")) {
            case "elected" -> notice(content, "check", "Trúng cử", resultName(election, ranked.optString("winner_id")), GREEN, MINT);
            case "tie" -> {
                JSONArray tied = ranked.optJSONArray("tied_candidate_ids");
                List<String> names = new ArrayList<>();
                if (tied != null) for (int i = 0; i < tied.length(); i++) names.add(resultName(election, tied.optString(i)));
                notice(content, "vote", "Đồng phiếu, chờ xử lý theo thể lệ", String.join(", ", names), WINE, ROSE);
            }
            default -> paragraph(content, "Chưa xác định được người trúng cử vì không còn phiếu có ứng viên tiếp tục.");
        }
        for (int i = 0; i < countsByRound.length(); i++) {
            JSONObject cycle = countsByRound.optJSONObject(i);
            if (cycle == null) continue;
            int active = cycle.optInt("active_ballots");
            space(content, 9);
            content.addView(heading("Vòng " + cycle.optInt("number"), 22));
            paragraph(content, active + " phiếu còn hiệu lực · " + cycle.optInt("exhausted_ballots") + " phiếu hết lựa chọn");
            if (!cycle.isNull("eliminated_candidate_id")) {
                paragraph(content, "Dừng xét · " + resultName(election, cycle.optString("eliminated_candidate_id")));
            }
            JSONArray counts = cycle.optJSONArray("candidates");
            if (counts == null) continue;
            for (int position = 0; position < counts.length(); position++) {
                JSONObject count = counts.optJSONObject(position);
                if (count != null) resultRow(resultName(election, count.optString("candidate_id")), count.optInt("votes"), active, true);
            }
        }
    }

    private String resultName(JSONObject election, String id) {
        JSONObject candidate = candidateById(election, id);
        return candidate == null ? id : candidate.optString("name");
    }

    private void renderContestResults(JSONObject election, JSONObject contest, int validBallots) {
        space(content, 9);
        content.addView(heading(contest.optString("title"), 22));
        paragraph(content, contest.optInt("seats") + " ghế · " + contest.optInt("blank_ballots") + " phiếu bỏ trống mục");
        int pending = contest.optInt("pending_seats");
        int vacant = contest.optInt("vacant_seats");
        if (pending > 0) paragraph(content, pending + " ghế chờ xử lý đồng phiếu");
        if (vacant > 0) paragraph(content, vacant + " ghế chưa có người trúng cử");
        JSONArray counts = contest.optJSONArray("candidates");
        if (counts == null) return;
        for (int i = 0; i < counts.length(); i++) {
            JSONObject count = counts.optJSONObject(i);
            if (count == null) continue;
            String id = count.optString("candidate_id");
            JSONObject candidate = candidateById(election, id);
            String name = candidate == null ? "Ứng viên" : candidate.optString("name");
            if (containsId(contest.optJSONArray("elected_candidate_ids"), id)) name += " · Trúng cử";
            else if (containsId(contest.optJSONArray("tied_candidate_ids"), id)) name += " · Đồng phiếu";
            resultRow(name, count.optInt("votes"), validBallots);
        }
    }

    private boolean containsId(JSONArray ids, String id) {
        if (ids != null) for (int i = 0; i < ids.length(); i++) {
            if (id.equals(ids.optString(i))) return true;
        }
        return false;
    }

    private void resultRow(String name, int count, int total) {
        resultRow(name, count, total, false);
    }

    private void resultRow(String name, int count, int total, boolean percent) {
        LinearLayout card = panel(CARD, RULE, 11);
        LinearLayout line = row();
        line.addView(label(name, 15, INK, MEDIUM), new LinearLayout.LayoutParams(0, -2, 1));
        String detail = percent && total > 0
                ? String.format(Locale.forLanguageTag("vi-VN"), "%d phiếu · %.1f%%", count, 100.0 * count / total)
                : count + " phiếu";
        line.addView(label(detail, 14, GREEN, MEDIUM));
        card.addView(line);
        if (total > 0 && count >= 0 && count <= total) {
            space(card, 5);
            LinearLayout track = row();
            track.setBackground(shape(MINT, 4, 0));
            if (count > 0) {
                View bar = new View(this);
                bar.setBackground(shape(GREEN, 4, 0));
                track.addView(bar, new LinearLayout.LayoutParams(0, -1, count));
            }
            if (count < total) track.addView(new View(this), new LinearLayout.LayoutParams(0, -1, total - count));
            card.addView(track, new LinearLayout.LayoutParams(-1, dp(6)));
        }
        content.addView(card);
        space(content, 6);
    }

    private String homeVotingStatus(JSONObject election) {
        if (!"voter".equals(user.optString("role"))) return "";
        if (election.optBoolean("vote_submitted")) return "Đã gửi phiếu";

        String status = election.optString("status");
        if (!"open".equals(status) && !"upcoming".equals(status)) return "";

        String right = eligibility(election);
        if (hasVotingRight(right)) return "open".equals(status) ? "Có thể bỏ phiếu" : "Đã được cấp quyền";
        return switch (right) {
            case "pending" -> "Chờ xét quyền bầu";
            case "ineligible" -> "Chưa đủ điều kiện";
            default -> "";
        };
    }

    private String statusLabel(JSONObject election) {
        return switch (election.optString("status")) {
            case "open" -> "Đang bỏ phiếu";
            case "upcoming" -> "Sắp mở";
            case "published" -> "Đã công bố kết quả";
            case "closed" -> "Đã đóng";
            default -> "Đợt bầu chọn";
        };
    }

    private String timeLabel(JSONObject election) {
        if ("open".equals(election.optString("status"))) return "Đóng lúc " + date(election.opt("closes_at"));
        if ("upcoming".equals(election.optString("status"))) return "Mở lúc " + date(election.opt("opens_at"));
        return "Đã đóng lúc " + date(election.opt("closes_at"));
    }

    static String date(Object timestamp) {
        if (timestamp == null || timestamp == JSONObject.NULL) return "Chưa cập nhật";
        try {
            if (timestamp instanceof Number number) {
                long time = number.longValue();
                return DATE.format(time > 10_000_000_000L ? Instant.ofEpochMilli(time) : Instant.ofEpochSecond(time));
            }
            return DATE.format(Instant.parse(timestamp.toString()));
        } catch (RuntimeException error) {
            return timestamp.toString();
        }
    }

    private String accountName() {
        String name = user.optString("full_name", user.optString("name")).trim();
        return name.isEmpty() ? accountRole() : name;
    }

    private String accountRole() {
        return "admin".equals(user.optString("role")) ? "Ban tổ chức" : "Cử tri";
    }

    private void renderAccount() {
        if (user == null) {
            renderWelcome();
            return;
        }
        screen(null, null, "account");
        content.addView(heading("Tài khoản cử tri", 34));
        space(content, 12);
        LinearLayout person = row();
        person.setBackground(shape(CARD, 18, RULE));
        person.setPadding(dp(16), dp(16), dp(16), dp(16));
        boolean admin = "admin".equals(user.optString("role"));
        String name = accountName();
        PortraitField.Avatar avatar = new PortraitField.Avatar(this, initials(name));
        person.addView(avatar, new LinearLayout.LayoutParams(dp(62), dp(62)));
        LinearLayout identity = column();
        identity.setPadding(dp(13), 0, 0, 0);
        identity.addView(heading(name, 23));
        paragraph(identity, user.optString("email"));
        identity.addView(label(accountRole(), 13, GREEN, MEDIUM));
        person.addView(identity, new LinearLayout.LayoutParams(0, -2, 1));
        if (user.optBoolean("has_portrait")) loadPortrait(repository::profilePortrait, avatar::show);
        content.addView(person);
        space(content, 12);
        if (admin) {
            content.addView(action("Quản trị bầu chọn", true, this::renderAdmin));
            space(content, 10);
        }

        LinearLayout settings = panel(CARD, RULE, 6);
        settings.addView(menuItem("edit", "Cập nhật hồ sơ", this::renderProfile));
        divider(settings, RULE);
        settings.addView(menuItem("lock", "Đổi mật khẩu", this::renderPasswordChange));
        divider(settings, RULE);
        settings.addView(menuItem("device", "Thiết bị và phiên đăng nhập", this::loadDevices));
        divider(settings, RULE);
        settings.addView(menuItem("help", "Hỗ trợ và tra cứu yêu cầu", () -> renderSupport(null, this::renderAccount)));
        content.addView(settings);

        space(content, 10);
        List<String> risks = DeviceAuthenticator.riskSignals(this, BuildConfig.EXPECTED_SIGNER_SHA256);
        if (!risks.isEmpty()) {
            notice(content, "shield", "Trạng thái thiết bị", String.join(" ", risks)
                    + " Bạn vẫn có thể dùng ứng dụng hoặc liên hệ ban tổ chức.", WINE, ROSE);
            space(content, 9);
        }
        content.addView(action("Đăng xuất", false, () -> confirm("Đăng xuất khỏi ứng dụng?",
                "Bạn cần đăng nhập lại để tiếp tục. Biên nhận đã lưu vẫn có trong tài khoản này.",
                "Đăng xuất", () -> endSession(false))));
        tabs("profile");
    }

    void confirm(String title, String message, String action, Runnable proceed) {
        if (activeDialog != null || running || biometricRunning || !recordInteraction()) return;
        showDialog(new AlertDialog.Builder(this).setTitle(title).setMessage(message)
                .setNegativeButton("Quay lại", (dialog, which) -> recordInteraction())
                .setPositiveButton(action, (dialog, which) -> {
                    if (recordInteraction()) proceed.run();
                }));
    }

    void showDialog(AlertDialog.Builder builder) {
        if (stopped || isFinishing() || !scheduleSessionCheck()) return;
        if (activeDialog != null) activeDialog.dismiss();
        AlertDialog dialog = builder.create();
        if (dialog.getWindow() != null) dialog.getWindow().addFlags(WindowManager.LayoutParams.FLAG_SECURE);
        activeDialog = dialog;
        dialog.setOnDismissListener(ignored -> {
            if (activeDialog == dialog) activeDialog = null;
        });
        dialog.show();
    }

    private void endSession(boolean idle) {
        int epoch = ++operationEpoch;
        if (biometric != null) biometric.cancel();
        biometric = null;
        biometricRunning = false;
        clearSessionScreen(idle ? "Phiên hết hạn sau 5 phút không thao tác. Vui lòng đăng nhập lại."
                : "Bạn đã đăng xuất trên điện thoại này.");
        executor.execute(() -> {
            try {
                repository.logout();
            } catch (Exception error) {
                if (!idle) runOnUiThread(() -> {
                    if (epoch == operationEpoch && user == null && !running && back == null) {
                        dialog("Chưa xác nhận thu hồi phiên trên máy chủ", "Phiên trên điện thoại đã kết thúc.");
                    }
                });
            }
        });
    }

    private void clearSessionScreen(String message) {
        sessionTimer.removeCallbacks(checkIdle);
        if (activeDialog != null) activeDialog.dismiss();
        hideKeyboard();
        user = null;
        detail = null;
        elections = new JSONArray();
        electionsLoaded = false;
        connectionError = null;
        onPortraitSelected = null;
        clearCandidatePortraits();
        sessionNotice = message;
        running = false;
        showBusy(false);
        renderWelcome();
    }

    private void renderDeviceChange(Runnable returnTo) {
        screen("Kích hoạt hoặc đổi máy", returnTo);
        content.addView(heading("Dùng điện thoại mới", 32));
        paragraph(content, "Nếu đã có mã, hãy kích hoạt trên máy này bằng email, mật khẩu và sinh trắc học.");
        space(content, 12);
        content.addView(action("Nhập mã kích hoạt", true, () -> renderLogin(() -> renderDeviceChange(returnTo), true)));
        space(content, 8);
        content.addView(action("Xin cấp lại mã", false, () -> renderSupport(null, () -> renderDeviceChange(returnTo), true)));
        space(content, 14);
        notice(content, "shield", "Quyền bầu đi theo tài khoản",
                "Khi ban bầu cử cấp mã mới, thiết bị cũ bị thu hồi. Nếu chưa gửi phiếu, bạn tiếp tục bỏ phiếu trên máy mới khi đợt còn mở.",
                GREEN, MINT);
    }

    private void renderProfile() {
        work(repository::profile, this::renderProfile);
    }

    private void renderProfile(JSONObject profile) {
        screen("Tài khoản cử tri", this::renderAccount);
        content.addView(heading("Hồ sơ tài khoản", 32));
        space(content, 11);
        EditText input = privateField(content, "Họ và tên", "", TEXT);
        input.setText(VoterDetailsForm.value(profile, "full_name"));
        content.addView(label("Email đăng nhập", 13, INK, MEDIUM));
        paragraph(content, VoterDetailsForm.value(profile, "email"));
        space(content, 14);
        content.addView(heading("Thông tin đối chiếu", 22));
        paragraph(content, "Bạn và ban bầu cử có quyền xem các thông tin dưới đây.");
        space(content, 9);
        VoterDetailsForm details = new VoterDetailsForm(this, content, profile);
        PortraitField portrait = new PortraitField(this, "Ảnh chân dung", "Ảnh hồ sơ dùng để ban bầu cử đối chiếu.");
        content.addView(portrait);
        if (profile.optBoolean("has_portrait")) loadPortrait(repository::profilePortrait, portrait::existing);
        space(content, 13);
        content.addView(action("Lưu hồ sơ", true, () -> {
            String name = string(input);
            if (name.isEmpty()) {
                input.setError("Nhập họ và tên.");
                return;
            }
            JSONObject values = details.values();
            if (values == null) return;
            byte[] selected = portrait.selected();
            hideKeyboard();
            work(() -> repository.updateProfile(name, selected, values), saved -> {
                renderAccount();
                message("Đã lưu hồ sơ.");
            });
        }));
    }

    private void renderPasswordChange() {
        screen("Tài khoản cử tri", this::renderAccount);
        content.addView(heading("Đổi mật khẩu", 32));
        paragraph(content, "Sau khi đổi mật khẩu, hãy đăng nhập lại trên thiết bị đã đăng ký.");
        space(content, 12);
        EditText current = field(content, "Mật khẩu hiện tại", "", PASSWORD);
        EditText next = field(content, "Mật khẩu mới", "Ít nhất 12 ký tự", PASSWORD);
        EditText confirmation = field(content, "Nhập lại mật khẩu mới", "", PASSWORD);
        content.addView(action("Đổi mật khẩu và đăng xuất", true, () -> {
            String existing = current.getText().toString();
            String updated = next.getText().toString();
            if (existing.isEmpty()) {
                current.setError("Nhập mật khẩu hiện tại.");
                return;
            }
            if (updated.length() < 12) {
                next.setError("Dùng ít nhất 12 ký tự.");
                return;
            }
            if (!updated.equals(confirmation.getText().toString())) {
                confirmation.setError("Mật khẩu mới chưa khớp.");
                return;
            }
            hideKeyboard();
            work(() -> {
                repository.changePassword(existing, updated);
                return true;
            }, done -> {
                renderAccount();
                dialog("Đã đổi mật khẩu", "Các phiên đăng nhập trước đã được thu hồi.");
            });
        }));
    }

    private void renderLogin(Runnable returnTo) {
        renderLogin(returnTo, false);
    }

    private void renderLogin(Runnable returnTo, boolean activate) {
        String title = activate ? "Kích hoạt thiết bị" : "Đăng nhập";
        screen(title, returnTo);
        if (activate) {
            paragraph(content, "Nhập mã ban bầu cử đã cấp cho tài khoản, sau đó xác nhận bằng sinh trắc học.");
            space(content, 12);
        }
        EditText email = field(content, "Email", "Nhập email đăng nhập", EMAIL);
        email.setText(user == null ? emailHint : user.optString("email"));
        EditText password = field(content, "Mật khẩu", "Nhập mật khẩu", PASSWORD);
        EditText activation = activate ? field(content, "Mã kích hoạt", "Ví dụ A7KM2Q9X",
                InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_CAP_CHARACTERS
                        | InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS) : null;
        content.addView(action(activate ? "Kích hoạt và đăng nhập" : "Đăng nhập", true, () -> {
            String address = string(email);
            String secret = password.getText().toString();
            if (!validateLogin(email, password, address, secret)) return;
            String code = activation == null ? "" : string(activation);
            if (activation != null && !code.replaceAll("[\\s-]", "").toUpperCase(Locale.ROOT)
                    .matches("[0-9A-HJKMNP-TV-Z]{8}")) {
                activation.setError("Nhập mã kích hoạt gồm 8 ký tự.");
                return;
            }
            emailHint = address;
            hideKeyboard();
            work(() -> repository.passwordLogin(address, secret, code), challenge -> prompt(challenge, password));
        }));
        if (activate) {
            space(content, 8);
            content.addView(action("Xin cấp lại mã", false, () -> {
                emailHint = string(email);
                renderSupport(null, () -> renderLogin(returnTo, true), true);
            }));
            return;
        }
        LinearLayout quickLogin = column();
        space(quickLogin, 8);
        quickLogin.addView(action("Đăng nhập bằng sinh trắc học", false, () -> {
            String address = string(email);
            hideKeyboard();
            work(() -> repository.beginBiometricLogin(address), challenge -> prompt(challenge, password));
        }));
        content.addView(quickLogin);
        Runnable showQuickLogin = () -> {
            boolean available = false;
            try {
                available = repository.canUseBiometrics(string(email));
            } catch (Exception ignored) {
                // Users can still verify this device with their password.
            }
            quickLogin.setVisibility(available ? View.VISIBLE : View.GONE);
        };
        showQuickLogin.run();
        email.addTextChangedListener(new TextWatcher() {
            @Override public void beforeTextChanged(CharSequence s, int start, int count, int after) {}
            @Override public void onTextChanged(CharSequence s, int start, int before, int count) { showQuickLogin.run(); }
            @Override public void afterTextChanged(Editable text) {}
        });
        space(content, 8);
        content.addView(action("Kích hoạt bằng mã", false, () -> {
            emailHint = string(email);
            renderLogin(() -> renderLogin(returnTo), true);
        }));
        space(content, 8);
        content.addView(action("Hỗ trợ kích hoạt thiết bị", false, () -> {
            emailHint = string(email);
            renderDeviceChange(() -> renderLogin(returnTo));
        }));
    }

    private void prompt(VoteRepository.Challenge challenge, EditText password) {
        showBiometric(callback -> repository.authenticate(this, challenge, callback),
                signature -> work(() -> repository.completeLogin(challenge, signature), member -> finishLogin(password)));
    }

    private void showBiometric(BiometricPromptRequest prompt, Result<byte[]> success) {
        if (biometricRunning || !recordInteraction()) return;
        int epoch = operationEpoch;
        biometricRunning = true;
        DeviceAuthenticator.Callback callback = new DeviceAuthenticator.Callback() {
            @Override public void onSuccess(byte[] signature) {
                if (stopped || epoch != operationEpoch) return;
                biometric = null;
                biometricRunning = false;
                if (recordInteraction()) success.receive(signature);
            }

            @Override public void onError(String error) {
                if (stopped || epoch != operationEpoch) return;
                biometric = null;
                biometricRunning = false;
                if (scheduleSessionCheck()) dialog("Chưa xác thực được", error);
            }
        };
        try {
            CancellationSignal signal = prompt.start(callback);
            if (biometricRunning && epoch == operationEpoch) biometric = signal;
        } catch (Exception error) {
            callback.onError(error.getMessage() == null ? "Hãy thử lại thao tác xác thực." : error.getMessage());
        }
    }

    private void finishLogin(EditText password) {
        sessionNotice = null;
        password.setText("");
        emailHint = user.optString("email");
        renderHome();
        refresh();
    }

    private void renderRegister() {
        screen("Mở tài khoản", this::renderAccount);
        content.addView(heading("Đăng ký cử tri", 34));
        paragraph(content, "Ban bầu cử đối chiếu hồ sơ với danh sách cử tri trước khi cấp mã kích hoạt thiết bị.");
        space(content, 15);
        EditText name = privateField(content, "Họ và tên", "Tên trong danh sách cử tri", TEXT);
        EditText email = field(content, "Email", "Nhập địa chỉ email", EMAIL);
        EditText password = field(content, "Mật khẩu", "Ít nhất 12 ký tự", PASSWORD);
        EditText confirmation = field(content, "Nhập lại mật khẩu", "", PASSWORD);
        content.addView(heading("Thông tin đối chiếu", 22));
        paragraph(content, "Ban bầu cử dùng số và ảnh căn cước để đối chiếu hồ sơ.");
        space(content, 9);
        EditText citizenId = privateField(content, "Số căn cước công dân", "Nhập 12 chữ số", InputType.TYPE_CLASS_NUMBER);
        IdentityPhotoField identityPhoto = new IdentityPhotoField(this);
        content.addView(identityPhoto);
        space(content, 12);
        VoterDetailsForm details = new VoterDetailsForm(this, content, null);
        PortraitField portrait = new PortraitField(this, "Ảnh chân dung (không bắt buộc)",
                "Bạn có thể bổ sung ảnh sau trong Tài khoản → Cập nhật hồ sơ.");
        content.addView(portrait);
        space(content, 15);
        content.addView(action("Gửi đăng ký", true, () -> {
            String fullName = string(name);
            String address = string(email);
            String secret = password.getText().toString();
            if (fullName.trim().isEmpty()) {
                name.setError("Nhập họ và tên.");
                return;
            }
            if (!validateLogin(email, password, address, secret)) return;
            if (secret.length() < 12) {
                password.setError("Dùng ít nhất 12 ký tự.");
                return;
            }
            if (!secret.equals(confirmation.getText().toString())) {
                confirmation.setError("Hai mật khẩu chưa khớp.");
                confirmation.requestFocus();
                return;
            }
            String number = string(citizenId);
            if (!number.matches("[0-9]{12}")) {
                citizenId.setError("Nhập đủ 12 chữ số căn cước.");
                citizenId.requestFocus();
                return;
            }
            byte[] document = identityPhoto.selected();
            if (document == null) {
                identityPhoto.requirePhoto();
                return;
            }
            JSONObject values = details.values();
            if (values == null) return;
            byte[] selected = portrait.selected();
            hideKeyboard();
            work(() -> {
                repository.register(address, secret, fullName, number, document, selected, values);
                return true;
            }, ignored -> {
                emailHint = address;
                password.setText("");
                confirmation.setText("");
                citizenId.setText("");
                screen("Đã gửi đăng ký", this::renderAccount);
                content.addView(heading("Chờ xác minh", 34));
                paragraph(content, "Ban bầu cử sẽ chuyển mã kích hoạt qua kênh liên hệ đã xác minh sau khi duyệt hồ sơ.");
                space(content, 14);
                content.addView(action("Hỏi ban tổ chức", true, () -> renderSupport(null, this::renderAccount)));
                space(content, 8);
                content.addView(action("Về tài khoản", false, this::renderAccount));
            });
        }));
    }

    private boolean validateLogin(EditText email, EditText password, String address, String secret) {
        if (!android.util.Patterns.EMAIL_ADDRESS.matcher(address).matches()) {
            email.setError("Nhập một địa chỉ email hợp lệ.");
            return false;
        }
        if (secret.isEmpty()) {
            password.setError("Nhập mật khẩu.");
            return false;
        }
        return true;
    }

    private void renderSupport(String electionId, Runnable onBack) {
        renderSupport(electionId, onBack, false);
    }

    private void renderSupport(String electionId, Runnable onBack, boolean device) {
        screen(device ? "Hỗ trợ kích hoạt thiết bị" : "Hỗ trợ cử tri", onBack);
        paragraph(content, device
                ? "Dùng tài khoản cũ để xin mã mới. Ban bầu cử sẽ xác minh danh tính trước khi bàn giao mã."
                : "Gửi yêu cầu về quyền bầu, thiết bị, khả năng tiếp cận hoặc biên nhận.");
        space(content, 12);
        EditText email = field(content, "Email", "Nhập email đăng nhập", EMAIL);
        email.setText(user == null ? emailHint : user.optString("email"));
        EditText password = field(content, "Mật khẩu tài khoản", "Xác minh để gửi hoặc tra cứu", PASSWORD);
        Spinner category = device ? null : choices(content, "Lý do liên hệ", SUPPORT_LABELS);
        EditText notes = field(content, "Nội dung", device ? "Ví dụ máy cũ đã hỏng" : "Mô tả vấn đề cần hỗ trợ",
                LONG_TEXT);
        notes.setMinLines(3);
        content.addView(action("Gửi ban tổ chức", true, () -> {
            String address = string(email);
            String secret = password.getText().toString();
            String body = string(notes);
            if (!validateLogin(email, password, address, secret)) return;
            if (body.trim().isEmpty()) {
                notes.setError("Mô tả vấn đề cần hỗ trợ.");
                return;
            }
            String type = device ? "device" : SUPPORT_CODES[category.getSelectedItemPosition()];
            emailHint = address;
            hideKeyboard();
            work(() -> repository.support(address, secret, electionId, type, body), result -> {
                password.setText("");
                notes.setText("");
                if (result.optBoolean("already_open")) {
                    dialog("Đã có yêu cầu đổi máy", "Mở Tra cứu yêu cầu để xem trạng thái hoặc phản hồi.");
                } else {
                    dialog("Đã gửi yêu cầu", "Bạn có thể xem phản hồi trong mục Tra cứu yêu cầu.");
                }
            });
        }));
        space(content, 8);
        content.addView(action("Tra cứu yêu cầu", false, () -> {
            String address = string(email);
            String secret = password.getText().toString();
            if (!validateLogin(email, password, address, secret)) return;
            hideKeyboard();
            work(() -> repository.supportRequests(address, secret), requests -> {
                password.setText("");
                renderSupportRequests(requests, () -> renderSupport(electionId, onBack, device));
            });
        }));
    }

    private void renderSupportRequests(JSONArray requests, Runnable returnTo) {
        screen("Hỗ trợ cử tri", returnTo);
        content.addView(heading("Yêu cầu của bạn", 32));
        space(content, 12);
        if (requests.length() == 0) paragraph(content, "Tài khoản chưa gửi yêu cầu hỗ trợ.");
        for (int i = 0; i < requests.length(); i++) {
            JSONObject request = requests.optJSONObject(i);
            if (request == null) continue;
            String status = switch (request.optString("status")) {
                case "resolved" -> "Đã phản hồi";
                case "in_review" -> "Đang xử lý";
                default -> "Đã tiếp nhận";
            };
            LinearLayout card = panel(CARD, RULE, 14);
            card.addView(label(status, 13, GREEN, MEDIUM));
            paragraph(card, request.optString("message"));
            String resolution = request.optString("resolution");
            if (!resolution.trim().isEmpty() && !"null".equals(resolution)) {
                space(card, 6);
                card.addView(label("Phản hồi", 13, WINE, MEDIUM));
                paragraph(card, resolution);
            }
            content.addView(card);
            space(content, 8);
        }
    }

    private void loadDevices() {
        work(repository::devices, this::renderDevices);
    }

    private void renderDevices(JSONArray devices) {
        screen("Bảo mật tài khoản", this::renderAccount);
        content.addView(heading("Thiết bị và phiên", 32));
        space(content, 12);
        if (devices.length() == 0) paragraph(content, "Chưa có thiết bị đang hoạt động.");
        for (int i = 0; i < devices.length(); i++) {
            JSONObject device = devices.optJSONObject(i);
            if (device == null) continue;
            boolean current = device.optBoolean("current");
            LinearLayout box = panel(CARD, RULE, 12);
            box.addView(label(device.optString("label", device.optString("name", "Thiết bị Android")), 17, INK, MEDIUM));
            if (current) box.addView(label("Thiết bị hiện tại", 13, GREEN, MEDIUM));
            if ("revoked".equals(device.optString("status"))) box.addView(label("Đã thu hồi", 13, MUTED, MEDIUM));
            if (device.has("created_at")) paragraph(box, "Đăng ký lúc " + date(device.opt("created_at")));
            if (!current && "active".equals(device.optString("status"))) {
                space(box, 8);
                box.addView(action("Thu hồi thiết bị", false, () -> confirm("Thu hồi thiết bị?",
                        "Các phiên trên thiết bị này sẽ kết thúc.", "Thu hồi", () -> work(() -> {
                            repository.revokeDevice(device.optString("id"));
                            return repository.devices();
                        }, this::renderDevices))));
            }
            content.addView(box);
            space(content, 8);
        }
        space(content, 8);
        content.addView(action("Xin cấp mã cho máy mới", false,
                () -> renderSupport(null, this::loadDevices, true)));
    }

    Spinner choices(LinearLayout into, String title, String[] options) {
        into.addView(label(title, 13, INK, MEDIUM));
        Spinner field = new Spinner(this);
        field.setMinimumHeight(dp(48));
        ArrayAdapter<String> adapter = new ArrayAdapter<>(this, android.R.layout.simple_spinner_item, options);
        adapter.setDropDownViewResource(android.R.layout.simple_spinner_dropdown_item);
        field.setAdapter(adapter);
        field.setContentDescription(title);
        into.addView(field);
        space(into, 10);
        return field;
    }

    private void renderAdmin() {
        new AdminScreens(this, repository).show(this::renderAccount);
    }

    void choosePortrait(PortraitSelection selected) {
        if (onPortraitSelected != null) return;
        hideKeyboard();
        Intent picker = new Intent(Intent.ACTION_OPEN_DOCUMENT)
                .addCategory(Intent.CATEGORY_OPENABLE).setType("image/*")
                .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
        onPortraitSelected = selected;
        try {
            startActivityForResult(picker, PICK_PORTRAIT);
        } catch (ActivityNotFoundException unavailable) {
            onPortraitSelected = null;
            dialog("Không mở được bộ chọn ảnh", "Bạn cần một ứng dụng quản lý ảnh hoặc tệp trên thiết bị.");
        }
    }

    @Override protected void onActivityResult(int request, int result, Intent data) {
        super.onActivityResult(request, result, data);
        if (request != PICK_PORTRAIT) return;
        PortraitSelection selected = onPortraitSelected;
        onPortraitSelected = null;
        Uri image = data == null ? null : data.getData();
        if (selected == null || result != RESULT_OK || image == null) return;
        work(() -> {
            byte[] bytes = Portraits.prepare(this, image);
            return new PickedPortrait(bytes, Portraits.decode(bytes));
        }, portrait -> selected.receive(portrait.bytes(), portrait.preview()));
    }

    void clearCandidatePortraits() {
        candidatePortraits.evictAll();
    }

    void candidatePortrait(String electionId, String candidateId, Consumer<Bitmap> preview) {
        String key = electionId + "/" + candidateId;
        Bitmap cached = candidatePortraits.get(key);
        if (cached != null) {
            preview.accept(cached);
            return;
        }
        loadPortrait(() -> repository.candidatePortrait(electionId, candidateId), bitmap -> {
            candidatePortraits.put(key, bitmap);
            preview.accept(bitmap);
        });
    }

    void loadPortrait(Operation<byte[]> source, Consumer<Bitmap> preview) {
        portraitExecutor.execute(() -> {
            try {
                byte[] photo = source.run();
                Bitmap bitmap = photo == null ? null : Portraits.decode(photo);
                if (bitmap != null) runOnUiThread(() -> {
                    if (!stopped && !isFinishing()) preview.accept(bitmap);
                });
            } catch (Exception unavailable) {
                // Keep the local avatar when an optional preview cannot be loaded.
            }
        });
    }

    interface PortraitSelection { void receive(byte[] bytes, Bitmap preview); }
    private record PickedPortrait(byte[] bytes, Bitmap preview) {}

    static String string(EditText input) {
        return input.getText().toString().trim();
    }

    void dialog(String title, String text) {
        showDialog(new AlertDialog.Builder(this).setTitle(title).setMessage(text)
                .setPositiveButton("Đóng", (dialog, which) -> recordInteraction()));
    }

    <T> void work(Operation<T> job, Result<T> result) {
        work(job, result, error -> dialog("Chưa thực hiện được", error));
    }

    <T> void work(Operation<T> job, Result<T> result, Result<String> problem) {
        if (running || stopped || !scheduleSessionCheck()) return;
        int epoch = operationEpoch;
        running = true;
        showBusy(true);
        executor.execute(() -> {
            try {
                T data = job.run();
                runOnUiThread(() -> finishWork(epoch, () -> result.receive(data)));
            } catch (Exception error) {
                String text = error.getMessage();
                String shown = text == null || text.trim().isEmpty() ? "Thử lại hoặc liên hệ ban tổ chức." : text;
                runOnUiThread(() -> finishWork(epoch, () -> problem.receive(shown)));
            }
        });
    }

    private void finishWork(int epoch, Runnable callback) {
        if (stopped || isFinishing() || epoch != operationEpoch) return;
        running = false;
        boolean signedIn = user != null;
        JSONObject active = repository.currentUser();
        if (signedIn && active == null) {
            clearSessionScreen("Vui lòng đăng nhập lại để tiếp tục.");
            return;
        }
        user = active;
        if (!scheduleSessionCheck()) return;
        showBusy(false);
        callback.run();
    }

    interface Operation<T> { T run() throws Exception; }
    interface Result<T> { void receive(T result); }
    interface BiometricPromptRequest { CancellationSignal start(DeviceAuthenticator.Callback callback) throws Exception; }
}
