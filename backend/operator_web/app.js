"use strict";

const byId = id => document.getElementById(id);
const DATE = new Intl.DateTimeFormat("vi-VN", {
    dateStyle: "short", timeStyle: "short", timeZone: "Asia/Ho_Chi_Minh",
});
const NUMBER = new Intl.NumberFormat("vi-VN");
const PERCENT = new Intl.NumberFormat("vi-VN", {style: "percent", maximumFractionDigits: 1});
const PAGES = {overview: "Tổng quan", registrations: "Duyệt đăng ký", eligibility: "Quyền bỏ phiếu", activation: "Mã kích hoạt", support: "Yêu cầu hỗ trợ", elections: "Cuộc bầu", results: "Kết quả"};
const BALLOT_LABELS = {single: "Bầu một người", committee: "Bầu một ban", positions: "Bầu theo vị trí",
    poll: "Biểu quyết và lấy ý kiến", confidence: "Bỏ phiếu tín nhiệm", ranked: "Bầu theo thứ tự ưu tiên"};
const POLL_PRESET = ["Tán thành", "Không tán thành", "Không ý kiến"];
const CONFIDENCE_LEVELS = ["Tín nhiệm cao", "Tín nhiệm", "Tín nhiệm thấp"];
const ELECTION_STATUS = {open: "Đang mở", upcoming: "Sắp mở", closed: "Đã đóng", published: "Đã công bố"};
const ELIGIBILITY = {approved: "Đủ điều kiện", pending: "Chờ xác minh", ineligible: "Không đủ điều kiện"};
const state = {page: "overview", selected: "", elections: [], voters: [], accounts: [],
    voterRequest: 0, accountRequest: 0, editing: null, initialRoster: null, confidence: []};
const SUPPORT_CATEGORY = {device: "Đổi hoặc mất điện thoại", eligibility: "Quyền bỏ phiếu",
    accessibility: "Khả năng tiếp cận", ballot: "Phiếu và biên nhận", other: "Hỗ trợ khác"};
const SUPPORT_STATUS = {open: "Mới tiếp nhận", in_review: "Đang xử lý", resolved: "Đã xử lý"};
const support = {items: [], selected: "", loading: 0};
const registration = {voters: null, listRequest: 0, profileRequest: 0, selected: ""};

function element(tag, text = "", className = "") {
    const node = document.createElement(tag);
    node.textContent = text;
    if (className) node.className = className;
    return node;
}

function icon(name) {
    const svgNamespace = "http://www.w3.org/2000/svg";
    const symbol = document.createElementNS(svgNamespace, "svg");
    const use = document.createElementNS(svgNamespace, "use");
    symbol.setAttribute("class", "icon");
    symbol.setAttribute("aria-hidden", "true");
    symbol.setAttribute("focusable", "false");
    use.setAttribute("href", "#icon-" + name);
    symbol.append(use);
    return symbol;
}

function feedback(id, text, error = false) {
    const target = byId(id);
    target.hidden = !text;
    target.classList.toggle("error", error);
    target.textContent = text;
}

async function api(path, method = "GET", body) {
    const headers = body === undefined ? {} : {"Content-Type": "application/json"};
    const response = await fetch(`/operator/api${path}`, {method, headers, body: body === undefined ? undefined : JSON.stringify(body)});
    const value = await response.json();
    if (!response.ok) {
        const error = new Error(value.error?.message || "Chưa thực hiện được thao tác.");
        error.status = response.status;
        throw error;
    }
    return value;
}

function showLogin(message = "") {
    state.voterRequest++;
    state.page = "overview";
    state.selected = "";
    state.elections = [];
    state.voters = [];
    clearActivation();
    closeEditor();
    clearRegistrations();
    clearSupport();
    byId("support-filter").value = "pending";
    byId("eligibility-form").reset();
    byId("voter-search").value = "";
    for (const id of ["activation-code", "overview-election", "metrics", "overview-list", "voter-list", "election-list", "results", "accounts", "current-election"]) {
        byId(id).replaceChildren();
    }
    byId("activation-code").hidden = true;
    byId("workspace").hidden = true;
    byId("login-view").hidden = false;
    byId("login").reset();
    feedback("login-status", message, Boolean(message));
}

async function work(button, task, notice, feedbackId = "status") {
    if (button) button.disabled = true;
    feedback(feedbackId, "Đang xử lý…");
    try {
        await task();
        feedback(feedbackId, notice);
    } catch (error) {
        if (error.status === 401 && feedbackId !== "login-status") showLogin("Phiên đã hết hạn. Hãy đăng nhập lại.");
        else feedback(feedbackId, error.message, true);
    } finally {
        if (button) button.disabled = false;
        byId("reissue-submit").disabled = !byId("accounts").value;
        byId("eligibility-form").querySelector("button[type=submit]").disabled = !eligibilityOpen();
    }
}

function election() {
    return state.elections.find(item => item.id === state.selected);
}

function eligibilityOpen() {
    const item = election();
    return Boolean(item && ["upcoming", "open"].includes(item.status));
}

function selectElection(id) {
    state.selected = id;
    byId("current-election").value = id;
    byId("eligibility-form").reset();
    showPage(state.page, false);
}

function showPage(page, focus = true) {
    if (page !== state.page) feedback("status", "");
    if (state.page === "registrations" && page !== "registrations") clearRegistrations();
    if (state.page === "support" && page !== "support") clearSupport();
    if (state.page === "activation" && page !== "activation") clearActivation();
    state.page = page;
    state.voterRequest++;
    byId("current-election").hidden = ["registrations", "support", "activation"].includes(page);
    byId("page-title").textContent = PAGES[page];
    if (focus) byId("page-title").focus();
    for (const key of Object.keys(PAGES)) {
        byId(`view-${key}`).hidden = key !== page;
        const link = document.querySelector(`[data-view="${key}"]`);
        if (key === page) link.setAttribute("aria-current", "page");
        else link.removeAttribute("aria-current");
    }
    switch (page) {
        case "overview": renderOverview(); break;
        case "registrations": void loadRegistrations(); break;
        case "eligibility": void loadVoters(); break;
        case "activation": void renderAccounts(); break;
        case "support": void loadSupport(); break;
        case "elections": renderElections(); break;
        case "results": renderResults(); break;
    }
}

async function loadDashboard() {
    const data = await api("/dashboard");
    state.elections = data.elections;
    if (!election()) state.selected = (data.elections.find(item => item.status === "open") || data.elections[0])?.id || "";
    const field = byId("current-election");
    field.replaceChildren(...(data.elections.length
        ? data.elections.map(item => new Option(item.title, item.id))
        : [new Option("Chưa có đợt bầu", "")]));
    field.value = state.selected;
    field.disabled = !state.selected;
    showPage(state.page, false);
}

async function enter(account) {
    await loadDashboard();
    byId("operator-email").textContent = account.email;
    byId("login-view").hidden = true;
    byId("workspace").hidden = false;
    byId("page-title").focus();
}

function metric(parent, title, value, detail, symbol = "results") {
    const card = element("article", "", "metric");
    const heading = element("div", "", "metric-heading");
    heading.append(icon(symbol), element("span", title));
    card.append(heading, element("strong", value), element("p", detail, "muted"));
    parent.append(card);
}

function pill(map, status) {
    return element("span", map[status] || "Chưa rõ", `status-pill ${status in map ? status : ""}`);
}

function progress(label, value, total) {
    const bar = element("progress");
    bar.max = total || 1;
    bar.value = value;
    bar.setAttribute("aria-label", label);
    return bar;
}

function renderOverview() {
    const item = election();
    const overview = byId("overview-election");
    overview.hidden = !item;
    overview.replaceChildren();
    if (item) {
        const summary = element("div", "", "overview-summary");
        summary.append(pill(ELECTION_STATUS, item.status), element("h2", item.title));
        const upcoming = item.status === "upcoming";
        const date = upcoming ? item.opens_at : item.closes_at;
        if (date) {
            const label = upcoming ? "Mở lúc" : item.status === "open" ? "Đóng lúc" : "Đã đóng lúc";
            const timing = element("p", "", "overview-time");
            timing.append(icon("calendar"), element("span", `${label} ${DATE.format(new Date(date))} (GMT+7)`));
            summary.append(timing);
        }
        overview.append(summary);
    }
    const metrics = byId("metrics");
    metrics.replaceChildren();
    metric(metrics, "Phiếu đã tiếp nhận", NUMBER.format(item?.received || 0), "Trong đợt đang chọn", "vote");
    metric(metrics, "Cử tri đủ điều kiện", NUMBER.format(item?.eligible || 0), "Đã được duyệt quyền bỏ phiếu", "rights");
    metric(metrics, "Tỷ lệ tham gia", item?.eligible ? PERCENT.format(item.received / item.eligible) : "—", "Trên số cử tri đủ điều kiện");
    metric(metrics, "Đợt đang mở", NUMBER.format(state.elections.filter(row => row.status === "open").length), `${state.elections.length} đợt bầu trong hệ thống`, "calendar");

    const list = byId("overview-list");
    list.replaceChildren();
    if (!state.elections.length) list.append(element("p", "Chưa có đợt bầu.", "muted"));
    for (const row of state.elections) {
        const section = element("div", "", "chart-row");
        const heading = element("div", "", "chart-label");
        heading.append(element("strong", row.title), pill(ELECTION_STATUS, row.status));
        section.append(heading, progress(`Tiến độ ${row.title}`, row.received, row.eligible),
            element("small", `${NUMBER.format(row.received)} đã tiếp nhận · ${NUMBER.format(row.eligible)} đủ điều kiện`));
        list.append(section);
    }
}

function displayCode(id, account, code, expires) {
    const box = byId(id);
    const close = element("button", "Ẩn mã");
    close.type = "button";
    close.addEventListener("click", () => { box.hidden = true; box.replaceChildren(); });
    box.replaceChildren(element("p", `Mã dành cho ${account}`), element("strong", code),
        element("p", "Chuyển mã trực tiếp cho người dùng qua kênh đã xác minh."),
        element("p", expires ? `Hạn dùng ${DATE.format(new Date(expires))} (GMT+7)` : "Mã dùng một lần trong 72 giờ."), close);
    box.hidden = false;
    box.scrollIntoView({block: "nearest"});
}

function messageRow(table, colspan, message) {
    const tr = element("tr");
    const td = element("td", message, "muted");
    td.colSpan = colspan;
    tr.append(td);
    table.replaceChildren(tr);
}

function resetRegistrationReview(message = "Chọn một tài khoản để xem hồ sơ.") {
    registration.profileRequest++;
    registration.selected = "";
    byId("approve-registration").reset();
    byId("approve-registration").hidden = true;
    byId("registration-profile").replaceChildren();
    byId("registration-identity").replaceChildren();
    byId("registration-review-status").textContent = message;
    byId("registration-review-status").hidden = false;
    for (const row of byId("registration-list").rows) row.classList.remove("queue-selected");
}

function clearRegistrations() {
    registration.listRequest++;
    registration.voters = null;
    resetRegistrationReview();
    byId("registration-search").value = "";
    byId("registration-count").textContent = "";
    byId("registration-list").replaceChildren();
    byId("registration-code").replaceChildren();
    byId("registration-code").hidden = true;
    renderRegistrationConflicts([]);
}

async function loadRegistrations() {
    const request = ++registration.listRequest;
    const table = byId("registration-list");
    registration.voters = null;
    messageRow(table, 2, "Đang tải tài khoản chờ duyệt…");
    try {
        const {voters, identity_conflicts: conflicts = []} = await api("/registrations");
        if (request !== registration.listRequest) return;
        registration.voters = voters;
        renderRegistrationConflicts(conflicts);
        if (registration.selected && !voters.some(voter => voter.id === registration.selected)) {
            resetRegistrationReview("Tài khoản này đã được duyệt. Vào Mã kích hoạt nếu cần cấp lại mã.");
        }
        renderRegistrations();
    } catch (error) {
        if (request !== registration.listRequest) return;
        if (error.status === 401) showLogin("Phiên đã hết hạn. Hãy đăng nhập lại.");
        else messageRow(table, 2, error.message);
    }
}

function renderRegistrationConflicts(conflicts) {
    const panel = byId("registration-conflicts");
    panel.hidden = !conflicts.length;
    if (panel.hidden) panel.open = false;
    byId("registration-conflict-title").textContent = conflicts.length
        ? `${NUMBER.format(conflicts.length)} tài khoản có yêu cầu đăng ký trùng số căn cước` : "";
    byId("registration-conflict-list").replaceChildren(...conflicts.map(conflict => element("li",
        `${conflict.account_email} · ${NUMBER.format(conflict.attempts)} lần · Gần nhất ${DATE.format(new Date(conflict.last_seen))}`)));
}

function renderRegistrations() {
    if (!registration.voters) return;
    const table = byId("registration-list");
    const query = byId("registration-search").value.trim().toLocaleLowerCase("vi");
    const matches = registration.voters.filter(voter => `${voter.full_name} ${voter.email}`.toLocaleLowerCase("vi").includes(query));
    byId("registration-count").textContent = `${NUMBER.format(matches.length)} hồ sơ`;
    table.replaceChildren();
    if (!matches.length) messageRow(table, 2, query ? "Không tìm thấy tài khoản phù hợp." : "Chưa có tài khoản chờ duyệt.");
    for (const voter of matches) {
        const row = element("tr");
        row.classList.toggle("queue-selected", voter.id === registration.selected);
        const identity = element("td");
        identity.append(element("strong", voter.full_name), element("small", voter.email));
        const controls = element("td");
        action(controls, "Xem", () => void reviewRegistration(voter.id), "queue-button");
        row.append(identity, controls);
        table.append(row);
    }
}

async function reviewRegistration(id) {
    resetRegistrationReview("Đang tải hồ sơ đăng ký…");
    registration.selected = id;
    renderRegistrations();
    const request = registration.profileRequest;
    try {
        const voter = await api(`/registrations/${id}/profile`);
        if (request !== registration.profileRequest) return;
        if (voter.status !== "pending") {
            resetRegistrationReview("Tài khoản này đã được duyệt. Vào Mã kích hoạt nếu cần cấp lại mã.");
            await loadRegistrations();
            return;
        }
        const profile = byId("registration-profile");
        if (voter.has_portrait) {
            const photo = element("img");
            photo.alt = `Ảnh chân dung của ${voter.full_name}`;
            photo.src = `/operator/api/registrations/${id}/portrait`;
            profile.append(photo);
        }
        const details = element("dl");
        for (const [title, value] of [["Họ và tên", voter.full_name], ["Email", voter.email],
            ["Điện thoại", voter.phone], ["Ngày sinh", voter.birth_date], ["Đơn vị", voter.affiliation]]) {
            if (value) details.append(element("dt", title), element("dd", value));
        }
        if (!voter.has_portrait) details.append(element("dt", "Chưa có ảnh chân dung"));
        profile.append(details);
        renderRegistrationIdentity(id, voter.citizen_id);
        byId("registration-review-status").hidden = true;
        byId("approve-registration").hidden = false;
        byId("approve-registration").elements.reason.focus();
    } catch (error) {
        if (request !== registration.profileRequest) return;
        if (error.status === 401) showLogin("Phiên đã hết hạn. Hãy đăng nhập lại.");
        else resetRegistrationReview(error.message);
    }
}

function renderRegistrationIdentity(id, citizenId) {
    const section = byId("registration-identity");
    section.append(element("h3", "Căn cước công dân"));
    if (!citizenId) {
        section.append(element("p", "Hồ sơ chưa có số và ảnh căn cước.", "muted"));
        return;
    }
    section.append(element("p", citizenId, "registration-identity-number"));
    const photoUrl = `/operator/api/registrations/${id}/identity-photo`;
    const link = element("a", "", "registration-identity-link");
    link.href = photoUrl;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    const photo = element("img");
    photo.alt = "Ảnh căn cước";
    photo.src = photoUrl;
    const caption = element("span", "Mở ảnh căn cước (tab mới)");
    photo.addEventListener("error", () => {
        photo.hidden = true;
        caption.textContent = "Thử mở lại ảnh căn cước";
    });
    link.append(photo, caption);
    section.append(link);
}

async function loadVoters() {
    const request = ++state.voterRequest;
    state.voters = [];
    const item = election();
    const table = byId("voter-list");
    const submit = byId("eligibility-form").querySelector("button[type=submit]");
    submit.disabled = !eligibilityOpen();
    if (!item) {
        messageRow(table, 3, "Tạo hoặc chọn một đợt bầu để xét quyền.");
        return;
    }
    messageRow(table, 3, "Đang tải danh sách…");
    try {
        const data = await api(`/elections/${item.id}/eligibility`);
        if (request !== state.voterRequest) return;
        state.voters = data.voters;
        renderVoters();
    } catch (error) {
        if (request !== state.voterRequest) return;
        if (error.status === 401) showLogin("Phiên đã hết hạn. Hãy đăng nhập lại.");
        else messageRow(table, 3, error.message);
    }
}

function renderVoters() {
    if (!election()) return;
    const table = byId("voter-list");
    const keyword = byId("voter-search").value.trim().toLocaleLowerCase("vi");
    const matches = state.voters.filter(voter => `${voter.full_name} ${voter.email}`.toLocaleLowerCase("vi").includes(keyword));
    table.replaceChildren();
    if (!matches.length) messageRow(table, 3, "Không tìm thấy cử tri trong danh sách.");
    for (const voter of matches) {
        const tr = element("tr");
        const identity = element("td");
        identity.append(element("strong", voter.full_name), element("small", voter.email));
        if (voter.status === "unregistered") identity.append(element("small", "Chưa đăng ký"));
        if (voter.status === "pending") identity.append(element("small", "Tài khoản chờ duyệt"));
        const right = element("td");
        right.append(pill(ELIGIBILITY, voter.eligibility));
        if (voter.vote_submitted) right.append(element("small", "Đã sử dụng quyền bầu"));
        if (voter.reason) right.append(element("small", voter.reason));
        const cell = element("td");
        const edit = element("button", "Xét quyền");
        edit.type = "button";
        edit.disabled = !eligibilityOpen() || voter.vote_submitted;
        edit.addEventListener("click", () => {
            const fields = byId("eligibility-form").elements;
            fields.email.value = voter.email;
            fields.eligibility.value = voter.eligibility;
            fields.reason.value = voter.reason || "";
            fields.eligibility.focus();
        });
        cell.append(edit);
        tr.append(identity, right, cell);
        table.append(tr);
    }
}

function clearSupport() {
    support.loading++;
    support.items = [];
    byId("support-list").replaceChildren();
    byId("support-search").value = "";
    byId("support-count").textContent = "";
    byId("support-code").hidden = true;
    byId("support-code").replaceChildren();
    renderSupportDetail("");
}

async function loadSupport() {
    const request = ++support.loading;
    const table = byId("support-list");
    messageRow(table, 2, "Đang tải yêu cầu…");
    try {
        const data = await api("/support");
        if (request !== support.loading) return;
        support.items = data.requests;
        renderSupportList(true);
    } catch (error) {
        if (request !== support.loading) return;
        if (error.status === 401) showLogin("Phiên đã hết hạn. Hãy đăng nhập lại.");
        else messageRow(table, 2, error.message);
    }
}

function renderSupportList(refreshDetail = false) {
    const filter = byId("support-filter").value;
    const query = byId("support-search").value.trim().toLocaleLowerCase("vi");
    const visible = support.items.filter(item => {
        if (!`${item.full_name || ""} ${item.email}`.toLocaleLowerCase("vi").includes(query)) return false;
        if (filter === "pending") return item.status !== "resolved";
        if (filter === "device") return item.category === "device";
        if (filter === "resolved") return item.status === "resolved";
        return true;
    });
    const table = byId("support-list");
    byId("support-count").textContent = `${NUMBER.format(visible.length)} yêu cầu`;
    table.replaceChildren();
    if (!visible.length) messageRow(table, 2, "Chưa có yêu cầu phù hợp.");
    for (const item of visible) {
        const row = element("tr");
        row.dataset.id = item.id;
        row.classList.toggle("queue-selected", item.id === support.selected);
        const identity = element("td");
        identity.append(element("strong", item.full_name || item.email),
            element("small", SUPPORT_CATEGORY[item.category]),
            pill(SUPPORT_STATUS, item.status));
        const commands = element("td");
        action(commands, "Xem", () => renderSupportDetail(item.id, true), "queue-button");
        row.append(identity, commands);
        table.append(row);
    }
    const selected = visible.some(item => item.id === support.selected) ? support.selected : "";
    if (refreshDetail || selected !== support.selected) renderSupportDetail(selected);
}

function renderSupportDetail(id, focus = false) {
    const item = support.items.find(entry => entry.id === id);
    support.selected = item ? id : "";
    for (const row of byId("support-list").rows) row.classList.toggle("queue-selected", row.dataset.id === support.selected && Boolean(item));
    const detail = byId("support-detail");
    const reply = byId("support-reply");
    const reissue = byId("support-reissue");
    reply.reset();
    reissue.reset();
    detail.replaceChildren();
    detail.hidden = !item;
    byId("support-empty").hidden = Boolean(item);
    const replyPanel = byId("support-reply-panel");
    const reissuePanel = byId("support-reissue-panel");
    replyPanel.hidden = !item || item.status === "resolved";
    reissuePanel.hidden = replyPanel.hidden || item.category !== "device" || item.account_status !== "active";
    replyPanel.open = !replyPanel.hidden && reissuePanel.hidden;
    reissuePanel.open = false;
    if (!item) return;
    const title = element("h3", SUPPORT_CATEGORY[item.category]);
    title.tabIndex = -1;
    detail.append(title, element("p", item.email, "muted"),
        element("p", DATE.format(new Date(item.created_at)) + " · " + SUPPORT_STATUS[item.status], "muted"),
        element("p", item.message, "support-message"));
    if (item.election_id) {
        const electionTitle = state.elections.find(entry => entry.id === item.election_id)?.title || item.election_id;
        detail.append(element("p", electionTitle, "muted"));
    }
    if (item.status === "resolved" && item.resolution) {
        detail.append(element("strong", "Phản hồi đã gửi"), element("p", item.resolution, "support-message"));
    } else {
        reply.elements.resolution.value = item.resolution || "";
    }
    if (focus) title.focus();
}

async function renderAccounts() {
    const request = ++state.accountRequest;
    try {
        const data = await api("/accounts");
        if (request !== state.accountRequest) return;
        state.accounts = data.accounts.filter(item => item.status === "active");
        filterAccounts();
    } catch (error) {
        if (request !== state.accountRequest) return;
        if (error.status === 401) showLogin("Phiên đã hết hạn. Hãy đăng nhập lại.");
        else feedback("status", error.message, true);
    }
}

function filterAccounts() {
    const select = byId("accounts");
    const previous = select.value;
    const query = byId("activation-search").value.trim().toLocaleLowerCase("vi");
    const matches = [];
    for (const item of state.accounts) {
        const label = `${item.email} · ${item.role === "admin" ? "Quản trị" : "Cử tri"}`;
        if (label.toLocaleLowerCase("vi").includes(query)) matches.push(new Option(label, item.email));
    }
    const prompt = new Option(matches.length ? "Chọn tài khoản" : "Không có tài khoản phù hợp", "");
    prompt.disabled = true;
    select.replaceChildren(prompt, ...matches);
    select.value = matches.some(option => option.value === previous) ? previous : "";
    byId("reissue-submit").disabled = !select.value;
}

function clearActivation() {
    state.accountRequest++;
    state.accounts = [];
    byId("reissue").reset();
    byId("create-admin").reset();
    byId("admin-creation-panel").open = false;
    byId("activation-code").replaceChildren();
    byId("activation-code").hidden = true;
    filterAccounts();
}

function action(cell, text, handler, className) {
    const button = element("button", text, className);
    button.type = "button";
    button.addEventListener("click", () => handler(button));
    cell.append(button);
}

function renderElections() {
    const table = byId("election-list");
    table.replaceChildren();
    if (!state.elections.length) messageRow(table, 4, "Chưa có đợt bầu.");
    for (const item of state.elections) {
        const tr = element("tr");
        const name = element("td");
        name.append(element("strong", item.title), element("small", BALLOT_LABELS[item.ballot?.mode] || BALLOT_LABELS.single),
            element("small", `Đóng lúc ${DATE.format(new Date(item.closes_at))} (GMT+7)`));
        const status = element("td");
        status.append(pill(ELECTION_STATUS, item.status));
        const operations = element("td");
        const buttons = element("div", "", "actions");
        operations.append(buttons);
        if (item.status === "upcoming") action(buttons, "Sửa", () => openEditor(item));
        if (item.status === "open") action(buttons, "Kết thúc sớm", button => closeOrPublish(item, button, true), "danger");
        if (item.status === "closed") action(buttons, "Kiểm phiếu và công bố", button => closeOrPublish(item, button, false), "primary");
        if (item.status === "published") action(buttons, "Xem kết quả", () => {
            state.selected = item.id;
            byId("current-election").value = item.id;
            showPage("results");
        });
        tr.append(name, status, element("td", NUMBER.format(item.received)), operations);
        table.append(tr);
    }
}

function closeOrPublish(item, button, close) {
    const verb = close ? "Dừng nhận phiếu cho" : "Công bố kết quả của";
    if (!window.confirm(`${verb} “${item.title}”?`)) return;
    void work(button, async () => {
        await api(`/elections/${item.id}/${close ? "close" : "publish"}`, "POST", {});
        state.selected = item.id;
        if (!close) state.page = "results";
        await loadDashboard();
    }, close ? "Đã kết thúc đợt bầu." : "Đã công bố kết quả.");
}

function renderResults() {
    const panel = byId("results");
    panel.replaceChildren();
    const item = election();
    if (!item?.results) {
        panel.append(element("h2", item?.title || "Chưa có đợt bầu"), element("p", "Biểu đồ sẽ xuất hiện sau khi công bố kết quả.", "muted"));
        return;
    }
    const results = item.results;
    panel.append(element("h2", item.title));
    const counts = element("div", "", "metrics");
    metric(counts, "Phiếu tiếp nhận", NUMBER.format(results.total_ballots), "Trong thùng phiếu");
    metric(counts, "Phiếu hợp lệ", NUMBER.format(results.valid_ballots), "Gồm cả phiếu trắng");
    metric(counts, "Phiếu không hợp lệ", NUMBER.format(results.invalid_ballots), "Sau khi kiểm phiếu");
    panel.append(counts);
    if (results.ranked) {
        renderRankedResults(panel, item, results.ranked);
        panel.append(element("p", `Phiếu trắng · ${NUMBER.format(results.blank_ballots)}`, "muted"));
        return;
    }
    if (typeof results.response_ballots === "number") {
        panel.append(element("h3", "Phân bố ý kiến"), element("p",
            `${NUMBER.format(results.response_ballots)} phiếu có lựa chọn · ${NUMBER.format(results.blank_ballots)} phiếu trắng`, "muted"));
        const rows = resultRows(item, results.candidates, item.ballot?.mode !== "confidence");
        renderResultChart(panel, rows, results.response_ballots);
        return;
    }
    if (results.contests) {
        panel.append(element("p", `Phiếu trắng cả đợt · ${NUMBER.format(results.blank_ballots)}`, "muted"));
        for (const contest of results.contests) {
            const block = element("section", "", "contest-results");
            block.append(element("h3", contest.title),
                element("p", `${contest.seats} ghế · ${contest.blank_ballots} phiếu bỏ trống mục`, "muted"));
            if (contest.pending_seats) block.append(element("p", `${contest.pending_seats} ghế chờ xử lý đồng phiếu`));
            if (contest.vacant_seats) block.append(element("p", `${contest.vacant_seats} ghế chưa có người trúng cử`));
            const rows = resultRows(item, contest.candidates);
            for (const row of rows) {
                if (contest.elected_candidate_ids.includes(row.id)) row.outcome = "Trúng cử";
                else if (contest.tied_candidate_ids.includes(row.id)) row.outcome = "Đồng phiếu";
            }
            renderResultChart(block, rows, results.valid_ballots);
            panel.append(block);
        }
        return;
    }
    panel.append(element("h3", "Phân bố phiếu hợp lệ"));
    const rows = resultRows(item, results.candidates);
    rows.push({name: "Phiếu trắng", votes: results.blank_ballots});
    renderResultChart(panel, rows, results.valid_ballots);
}

function renderRankedResults(panel, election, ranked) {
    const nameOf = id => election.candidates.find(entry => entry.id === id)?.name || id;
    const outcome = {
        elected: () => `Trúng cử · ${nameOf(ranked.winner_id)}`,
        tie: () => `Đồng phiếu ở vòng quyết định · ${ranked.tied_candidate_ids.map(nameOf).join(", ")}. Chờ xử lý theo thể lệ.`,
        no_votes: () => "Chưa xác định được người trúng cử vì không còn phiếu có ứng viên tiếp tục.",
    };
    panel.append(element("h3", "Kết quả theo vòng"), element("p", outcome[ranked.status]()));
    for (const round of ranked.rounds) {
        const block = element("section", "", "contest-results");
        block.append(element("h3", `Vòng ${round.number}`),
            element("p", `${round.active_ballots} phiếu còn hiệu lực · ${round.exhausted_ballots} phiếu hết lựa chọn`, "muted"));
        if (round.eliminated_candidate_id) block.append(element("p", `Dừng xét · ${nameOf(round.eliminated_candidate_id)}`));
        renderResultChart(block, resultRows(election, round.candidates), round.active_ballots);
        panel.append(block);
    }
}

function resultRows(election, counts, sort = true) {
    const rows = counts.map(candidate => ({
        id: candidate.candidate_id,
        name: election.candidates.find(entry => entry.id === candidate.candidate_id)?.name || candidate.candidate_id,
        votes: candidate.votes,
    }));
    return sort ? rows.sort((a, b) => b.votes - a.votes) : rows;
}

function renderResultChart(panel, rows, validBallots) {
    const chart = element("div", "", "chart");
    for (const {name, votes, outcome} of rows) {
        const row = element("div", "", "chart-row");
        const caption = element("div", "", "chart-label");
        const label = element("span", name);
        if (outcome) {
            label.append(document.createTextNode(" "), element("small", outcome,
                `status-pill ${outcome === "Trúng cử" ? "approved" : "pending"}`));
        }
        caption.append(label, element("strong",
            `${NUMBER.format(votes)} phiếu · ${PERCENT.format(validBallots ? votes / validBallots : 0)}`));
        row.append(caption, progress(name, votes, validBallots));
        chart.append(row);
    }
    panel.append(chart);
}

function localDate(value) {
    return new Date(new Date(value).getTime() + 7 * 3600000).toISOString().slice(0, 16);
}

function candidateSourcePicker(row, picker, useProfilePhoto) {
    action(picker, "Chọn từ danh sách cử tri", button => void work(button, async () => {
        const {voters} = await api("/candidate-sources");
        if (!voters.length) throw new Error("Chưa có cử tri nào có tài khoản đang hoạt động.");
        const selectedIds = new Set([...byId("candidates").children].map(item => item.dataset.voterId));
        const available = voters.filter(voter => !selectedIds.has(voter.id));
        if (!available.length) throw new Error("Tất cả cử tri đang hoạt động đã được chọn làm ứng viên.");
        const select = element("select");
        const empty = new Option("Chọn họ tên hoặc email", "", true, true);
        empty.disabled = true;
        select.append(empty, ...available.map(voter => new Option(`${voter.full_name} · ${voter.email}`, voter.id)));
        select.addEventListener("change", () => {
            const voter = available.find(item => item.id === select.value);
            if ([...byId("candidates").children].some(item => item.dataset.voterId === voter.id)) {
                select.value = "";
                feedback("status", "Cử tri này đã có trong danh sách ứng viên.", true);
                return;
            }
            row.dataset.voterId = voter.id;
            row.querySelector("[name=name]").value = voter.full_name;
            row.querySelector("[name=affiliation]").value = voter.affiliation || "";
            row.querySelector("h3").textContent = voter.full_name;
            picker.replaceChildren(element("p", `Cử tri đã chọn · ${voter.email}`, "muted"));
            useProfilePhoto.hidden = !voter.has_portrait;
            row.querySelector("[name=description]").focus();
        });
        const label = element("label", "Chọn cử tri");
        label.append(select);
        picker.replaceChildren(label);
        select.focus();
    }, ""));
}

function ballotPositions() {
    return [...byId("ballot-positions").children].map(row => ({
        id: row.dataset.id, title: row.querySelector("input").value.trim(),
    }));
}

function syncCandidatePositions() {
    const enabled = byId("ballot-mode").value === "positions";
    const positions = ballotPositions();
    for (const row of byId("candidates").children) {
        const select = row.querySelector("select[name=position_id]");
        const prior = select.value || row.dataset.positionId || "";
        select.replaceChildren(new Option("Chọn vị trí ứng cử", ""),
            ...positions.map((position, index) => new Option(position.title || `Vị trí ${index + 1}`, position.id)));
        select.value = positions.some(position => position.id === prior) ? prior : "";
        row.dataset.positionId = select.value;
        select.disabled = !enabled;
        select.required = enabled;
        select.parentElement.hidden = !enabled;
    }
}

function addBallotPosition(position = {}) {
    const list = byId("ballot-positions");
    if (list.children.length >= 20) return;
    const row = element("div", "", "position-editor");
    row.dataset.id = position.id || crypto.randomUUID();
    const label = element("label", "Tên vị trí");
    const title = element("input");
    title.required = true;
    title.maxLength = 160;
    title.value = position.title || "";
    title.placeholder = "Ví dụ Trưởng ban";
    title.addEventListener("input", syncCandidatePositions);
    label.append(title);
    row.append(label);
    action(row, "Bỏ vị trí", () => {
        row.remove();
        byId("add-ballot-position").disabled = false;
        syncCandidatePositions();
    });
    list.append(row);
    byId("add-ballot-position").disabled = list.children.length >= 20;
    return title;
}

function syncBallotMode() {
    const mode = byId("ballot-mode").value;
    const committee = mode === "committee";
    byId("committee-seats-label").hidden = !committee;
    byId("committee-seats").disabled = !committee;
    const positions = mode === "positions";
    byId("position-settings").hidden = !positions;
    if (positions && !byId("ballot-positions").children.length) {
        addBallotPosition();
        addBallotPosition();
    }
    for (const field of byId("ballot-positions").querySelectorAll("input")) field.disabled = !positions;
    syncCandidatePositions();
    const poll = mode === "poll";
    const confidence = mode === "confidence";
    for (const [id, visible] of [["candidate-settings", !poll && !confidence], ["poll-settings", poll], ["confidence-settings", confidence]]) {
        const section = byId(id);
        section.hidden = !visible;
        for (const field of section.querySelectorAll("input, textarea")) field.disabled = !visible;
    }
    const hints = {
        poll: "Cử tri chọn một phương án. Bạn có thể sửa mẫu biểu quyết thành một câu hỏi với các phương án riêng.",
        confidence: "Cử tri chọn một mức. Dùng tên đợt bầu để ghi người, đơn vị hoặc nội dung cần đánh giá.",
        ranked: "Cử tri xếp hạng ứng viên. Phiếu chuyển sang ưu tiên kế tiếp sau khi ứng viên đứng cuối bị loại. Nếu đồng phiếu tại bước loại, kết quả chờ xử lý theo thể lệ.",
    };
    const hint = byId("ballot-hint");
    hint.textContent = hints[mode] || "";
    hint.hidden = !hints[mode];
}

function readBallotStyle() {
    const mode = byId("ballot-mode").value;
    const positions = mode === "positions" ? ballotPositions() : [];
    if (mode === "positions" && positions.length < 2) throw new Error("Thêm ít nhất hai vị trí.");
    return {mode, seats: mode === "committee" ? byId("committee-seats").valueAsNumber : 1, positions};
}

function addCandidate(candidate = {}) {
    const parent = byId("candidates");
    if (parent.children.length >= 20) return;
    const row = element("div", "", "candidate form-grid");
    row.dataset.id = candidate.id || "";
    row.dataset.voterId = candidate.voter_id || "";
    row.dataset.positionId = candidate.position_id || "";
    const top = element("div", "", "section-heading");
    top.append(element("h3", candidate.name || "Ứng viên mới"));
    action(top, "Bỏ ứng viên", () => {
        row.remove();
        byId("add-candidate").disabled = false;
    });
    row.append(top);
    const picker = element("div");
    row.append(picker);
    const positionLabel = element("label", "Vị trí ứng cử");
    const position = element("select");
    position.name = "position_id";
    position.addEventListener("change", () => { row.dataset.positionId = position.value; });
    positionLabel.append(position);
    row.append(positionLabel);
    for (const [key, title, required] of [["name", "Tên ứng viên", true], ["affiliation", "Đơn vị", false], ["description", "Giới thiệu", true]]) {
        const label = element("label", title);
        const field = element(key === "description" ? "textarea" : "input");
        field.name = key;
        field.maxLength = key === "description" ? 2000 : 160;
        field.required = required;
        field.value = candidate[key] || "";
        label.append(field);
        row.append(label);
    }
    const label = element("label", candidate.id ? "Ảnh mới (tùy chọn)" : "Ảnh chân dung");
    const photo = element("input");
    photo.type = "file";
    photo.accept = "image/*";
    photo.required = !candidate.id;
    label.append(photo);
    row.append(label);
    const consent = element("label", "", "checkbox-label");
    const useProfilePhoto = element("input");
    useProfilePhoto.type = "checkbox";
    consent.append(useProfilePhoto, document.createTextNode("Dùng ảnh hồ sơ làm ảnh ứng viên công khai nếu không tải ảnh khác"));
    consent.hidden = true;
    useProfilePhoto.addEventListener("change", () => { photo.required = !candidate.id && !useProfilePhoto.checked; });
    row.append(consent);
    if (candidate.voter_id) picker.append(element("p", "Đã chọn từ danh sách cử tri", "muted"));
    else if (!candidate.id) candidateSourcePicker(row, picker, consent);
    parent.append(row);
    byId("add-candidate").disabled = parent.children.length >= 20;
    syncCandidatePositions();
}

function addPollOption({id, name = "", description = ""} = {}) {
    const parent = byId("poll-options");
    if (parent.children.length >= 20) return;
    const row = element("div", "", "candidate option-row");
    row.dataset.id = id || "";
    const label = element("label", "Tên phương án");
    const field = element("input");
    field.name = "name";
    field.required = true;
    field.maxLength = 160;
    field.value = name;
    label.append(field);
    const details = element("label", "Giải thích (tùy chọn)");
    const text = element("input");
    text.name = "description";
    text.maxLength = 2000;
    text.value = description;
    details.append(text);
    row.append(label, details);
    action(row, "Bỏ phương án", () => {
        row.remove();
        byId("add-poll-option").disabled = false;
    });
    parent.append(row);
    byId("add-poll-option").disabled = parent.children.length >= 20;
    return field;
}

function renderInitialVoters() {
    const roster = state.initialRoster;
    if (!roster) return;
    const keyword = byId("initial-voter-search").value.trim().toLocaleLowerCase("vi");
    const matches = roster.voters.filter(voter => `${voter.full_name} ${voter.email}`.toLocaleLowerCase("vi").includes(keyword));
    const count = byId("initial-voter-count");
    const toggle = byId("select-all-voters");
    const updateCount = () => {
        const all = roster.voters.length > 0 && roster.selected.size === roster.voters.length;
        toggle.textContent = all ? "Bỏ chọn tất cả" : "Chọn tất cả cử tri";
        toggle.disabled = !roster.loaded || !roster.voters.length;
        count.textContent = `Đã chọn ${NUMBER.format(roster.selected.size)}/${NUMBER.format(roster.voters.length)} cử tri`;
    };
    const list = byId("initial-voter-list");
    list.replaceChildren();
    if (!matches.length && roster.loaded) list.append(element("p", keyword ? "Không tìm thấy cử tri phù hợp." : "Chưa có cử tri đang hoạt động.", "muted"));
    for (const voter of matches) {
        const checkbox = element("input");
        checkbox.type = "checkbox";
        checkbox.checked = roster.selected.has(voter.id);
        checkbox.addEventListener("change", () => {
            if (checkbox.checked) roster.selected.add(voter.id);
            else roster.selected.delete(voter.id);
            updateCount();
        });
        const details = element("span", voter.full_name);
        details.append(element("small", voter.email));
        const label = element("label", "", "checkbox-label");
        label.append(checkbox, details);
        list.append(label);
    }
    updateCount();
}

async function loadInitialVoters() {
    const roster = state.initialRoster;
    if (!roster) return;
    const refresh = byId("refresh-initial-voters");
    refresh.disabled = true;
    feedback("initial-voter-feedback", "Đang tải danh sách cử tri…");
    try {
        const {voters} = await api("/voters");
        if (state.initialRoster !== roster) return;
        const activeIds = new Set(voters.map(voter => voter.id));
        roster.selected = new Set([...roster.selected].filter(id => activeIds.has(id)));
        roster.voters = voters;
        roster.loaded = true;
        feedback("initial-voter-feedback", "");
        renderInitialVoters();
    } catch (error) {
        if (state.initialRoster !== roster) return;
        if (error.status === 401) showLogin("Phiên đã hết hạn. Hãy đăng nhập lại.");
        else feedback("initial-voter-feedback", error.message, true);
    } finally {
        if (state.initialRoster === roster) refresh.disabled = false;
    }
}

function openEditor(item) {
    const form = byId("election-form");
    form.reset();
    form.hidden = false;
    byId("editor-title").textContent = item ? "Sửa đợt bầu" : "Tạo đợt bầu";
    state.editing = item?.id || null;
    state.initialRoster = item ? null : {voters: [], selected: new Set(), loaded: false};
    byId("initial-roster").hidden = Boolean(item);
    byId("initial-voter-search").value = "";
    if (!item) {
        renderInitialVoters();
        void loadInitialVoters();
    }
    form.elements.title.value = item?.title || "";
    form.elements.election_description.value = item?.description || "";
    form.elements.opens.value = localDate(item?.opens_at || Date.now() + 5 * 60000);
    form.elements.closes.value = localDate(item?.closes_at || Date.now() + 65 * 60000);
    byId("candidates").replaceChildren();
    byId("add-candidate").disabled = false;
    byId("ballot-positions").replaceChildren();
    byId("add-ballot-position").disabled = false;
    const mode = item?.ballot?.mode || "single";
    byId("ballot-mode").value = mode;
    byId("committee-seats").value = item?.ballot?.mode === "committee" ? item.ballot.seats : 2;
    for (const position of item?.ballot?.positions || []) addBallotPosition(position);
    const people = item && !["poll", "confidence"].includes(mode) ? item.candidates : [{}, {}];
    people.forEach(addCandidate);
    byId("poll-options").replaceChildren();
    byId("add-poll-option").disabled = false;
    const options = mode === "poll" ? item.candidates : POLL_PRESET.map(name => ({name}));
    options.forEach(addPollOption);
    state.confidence = mode === "confidence" ? item.candidates : CONFIDENCE_LEVELS.map(name => ({name}));
    byId("confidence-options").replaceChildren(...CONFIDENCE_LEVELS.map(name => element("li", name)));
    syncBallotMode();
    byId("editor-title").focus();
}

function closeEditor() {
    byId("candidates").replaceChildren();
    byId("poll-options").replaceChildren();
    state.confidence = [];
    byId("ballot-positions").replaceChildren();
    byId("election-form").reset();
    byId("election-form").hidden = true;
    state.editing = null;
    state.initialRoster = null;
    byId("initial-voter-list").replaceChildren();
}

async function portraitData(file) {
    const image = await createImageBitmap(file);
    try {
        const canvas = document.createElement("canvas");
        const ratio = Math.min(1, 720 / Math.max(image.width, image.height));
        canvas.width = Math.max(1, Math.round(image.width * ratio));
        canvas.height = Math.max(1, Math.round(image.height * ratio));
        const brush = canvas.getContext("2d");
        brush.fillStyle = "#fff";
        brush.fillRect(0, 0, canvas.width, canvas.height);
        brush.drawImage(image, 0, 0, canvas.width, canvas.height);
        for (const quality of [.87, .73, .58, .43]) {
            const data = canvas.toDataURL("image/jpeg", quality).split(",")[1];
            if (data && data.length <= 163840) return data.replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
        }
        throw new Error("Ảnh ứng viên quá lớn. Hãy chọn ảnh khác.");
    } finally {
        image.close();
    }
}

async function saveElection(form) {
    const id = state.editing;
    const fields = form.elements;
    const payload = {
        title: fields.title.value.trim(), description: fields.election_description.value.trim(),
        opens_at: new Date(`${fields.opens.value}+07:00`).toISOString(),
        closes_at: new Date(`${fields.closes.value}+07:00`).toISOString(),
        ballot: readBallotStyle(),
    };
    if (state.initialRoster) payload.eligible_voter_ids = [...state.initialRoster.selected];
    const mode = payload.ballot.mode;
    const candidates = mode === "confidence"
        ? state.confidence.map(({id, name, description}) => ({id, name, description}))
        : await readChoices(mode === "poll");
    const item = await api(id ? `/elections/${id}` : "/elections", id ? "PUT" : "POST", {...payload, candidates});
    state.selected = item.id;
    closeEditor();
    await loadDashboard();
}

async function readChoices(poll) {
    const rows = [...byId(poll ? "poll-options" : "candidates").children];
    if (rows.length < 2) throw new Error(poll ? "Hãy thêm ít nhất hai phương án." : "Đợt bầu cần ít nhất hai ứng viên.");
    return Promise.all(rows.map(async row => {
        const item = {};
        for (const field of row.querySelectorAll("[name]:not(:disabled)")) item[field.name] = field.value.trim();
        if (row.dataset.id) item.id = row.dataset.id;
        if (poll) return item;
        if (row.dataset.voterId) item.voter_id = row.dataset.voterId;
        const photo = row.querySelector("input[type=file]").files[0];
        if (photo) item.portrait = await portraitData(photo);
        else if (row.querySelector("input[type=checkbox]").checked) item.use_voter_portrait = true;
        return item;
    }));
}

byId("login").addEventListener("submit", event => {
    event.preventDefault();
    const fields = Object.fromEntries(new FormData(event.currentTarget));
    void work(event.submitter, async () => {
        const account = await api("/login", "POST", fields);
        byId("login").reset();
        await enter(account);
    }, "", "login-status");
});
byId("logout").addEventListener("click", event => void work(event.currentTarget, async () => {
    await api("/logout", "POST", {});
    showLogin();
}, ""));
byId("refresh").addEventListener("click", event => void work(event.currentTarget, loadDashboard, "Đã cập nhật dữ liệu."));
byId("current-election").addEventListener("change", event => selectElection(event.target.value));
for (const link of document.querySelectorAll("[data-view]")) link.addEventListener("click", () => showPage(link.dataset.view));
byId("voter-search").addEventListener("input", renderVoters);
byId("registration-search").addEventListener("input", renderRegistrations);
byId("approve-registration").addEventListener("submit", event => {
    event.preventDefault();
    const id = registration.selected;
    if (!id) return;
    const fields = Object.fromEntries(new FormData(event.currentTarget));
    void work(event.submitter, async () => {
        const result = await api(`/registrations/${id}/approve`, "POST", fields);
        if (state.page !== "registrations") return;
        if (registration.selected === id) resetRegistrationReview();
        displayCode("registration-code", result.email, result.activation_code, result.activation_expires_at);
        await loadRegistrations();
    }, "Đã duyệt tài khoản và cấp mã kích hoạt.");
});
byId("eligibility-form").addEventListener("submit", event => {
    event.preventDefault();
    if (!state.selected) return;
    const id = state.selected;
    const fields = Object.fromEntries(new FormData(event.currentTarget));
    void work(event.submitter, async () => {
        await api(`/elections/${id}/eligibility`, "PUT", fields);
        await loadDashboard();
    }, "Đã lưu quyết định.");
});
byId("support-filter").addEventListener("change", () => renderSupportList());
byId("support-search").addEventListener("input", () => renderSupportList());
byId("support-reply").addEventListener("submit", event => {
    event.preventDefault();
    const id = support.selected;
    if (!id) return;
    const fields = Object.fromEntries(new FormData(event.currentTarget));
    void work(event.submitter, async () => {
        await api("/support/" + id, "PUT", fields);
        if (state.page === "support") await loadSupport();
    }, "Đã lưu phản hồi cho cử tri.");
});
byId("support-reissue").addEventListener("submit", event => {
    event.preventDefault();
    const item = support.items.find(entry => entry.id === support.selected);
    const fields = event.currentTarget.elements;
    if (!item || !fields.verified.checked) return;
    if (!window.confirm("Thu hồi thiết bị cũ và cấp mã mới cho " + item.email + "?")) return;
    void work(event.submitter, async () => {
        const result = await api("/support/" + item.id + "/reissue", "POST",
            {reason: fields.reason.value, identity_verified: true});
        if (state.page !== "support") showPage("support");
        displayCode("support-code", result.email, result.activation_code, result.activation_expires_at);
        await loadSupport();
    }, "Đã cấp mã kích hoạt và hoàn tất yêu cầu.");
});
byId("reissue").addEventListener("submit", event => {
    event.preventDefault();
    const form = event.currentTarget;
    const fields = {email: form.elements.email.value, reason: form.elements.reason.value,
        identity_verified: form.elements.verified.checked};
    if (!window.confirm(`Cấp mã mới cho ${fields.email} và thu hồi thiết bị cũ?`)) return;
    void work(event.submitter, async () => {
        const result = await api("/accounts/reissue", "POST", fields);
        form.elements.reason.value = "";
        form.elements.verified.checked = false;
        displayCode("activation-code", result.email, result.activation_code, result.activation_expires_at);
    }, "Đã cấp mã kích hoạt mới.");
});
byId("activation-search").addEventListener("input", filterAccounts);
byId("accounts").addEventListener("change", () => { byId("reissue-submit").disabled = !byId("accounts").value; });
byId("create-admin").addEventListener("submit", event => {
    event.preventDefault();
    const form = event.currentTarget;
    const {confirmation, ...fields} = Object.fromEntries(new FormData(form));
    if (fields.password !== confirmation) {
        feedback("status", "Hai mật khẩu chưa khớp.", true);
        return;
    }
    void work(event.submitter, async () => {
        const result = await api("/admins", "POST", fields);
        form.reset();
        byId("admin-creation-panel").open = false;
        displayCode("activation-code", result.email, result.activation_code, result.activation_expires_at);
        await renderAccounts();
    }, "Đã tạo quản trị viên.");
});
byId("new-election").addEventListener("click", () => openEditor());
byId("initial-voter-search").addEventListener("input", renderInitialVoters);
byId("select-all-voters").addEventListener("click", () => {
    const roster = state.initialRoster;
    if (!roster?.loaded) return;
    roster.selected = roster.selected.size === roster.voters.length
        ? new Set() : new Set(roster.voters.map(voter => voter.id));
    renderInitialVoters();
});
byId("refresh-initial-voters").addEventListener("click", () => void loadInitialVoters());
byId("ballot-mode").addEventListener("change", syncBallotMode);
byId("add-ballot-position").addEventListener("click", () => addBallotPosition()?.focus());
byId("add-candidate").addEventListener("click", () => addCandidate());
byId("add-poll-option").addEventListener("click", () => addPollOption()?.focus());
byId("cancel-editor").addEventListener("click", closeEditor);
byId("election-form").addEventListener("submit", event => {
    event.preventDefault();
    const form = event.currentTarget;
    void work(event.submitter, () => saveElection(form), "Đã lưu đợt bầu.");
});
api("/session").then(enter).catch(error => {
    if (error.status !== 401) feedback("login-status", error.message, true);
}).finally(() => { byId("login").querySelector("button[type=submit]").disabled = false; });
