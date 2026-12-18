(function () {
    const BOOT = window.POSTCLONE_BOOT;
    if (!BOOT) return;

    const state = {
        workspaceId: BOOT.workspaceId,
        canEdit: BOOT.canEdit,
        isOwner: BOOT.isOwner,
        workspaceData: null,
        editingEnvId: null,
        exportingColId: null,
        expandedFolders: new Set(),
        searchQuery: "",
        openTabs: [],
        activeTabKey: null,
        subscription: null,
        currentRequest: defaultRequest(),
        lastResponse: null,
        respViewMode: "pretty",
    };

    function defaultRequest() {
        return {
            id: null,
            collection_id: null,
            name: "Untitled Request",
            method: "GET",
            url: "{{base_url}}",
            params: [],
            headers: [],
            auth_type: "none",
            auth_config: { token: "{{auth_token}}", username: "", password: "" },
            body_type: "none",
            body_raw_format: "json",
            body_raw: "",
            body_form: [],
            pre_request_script: "",
            post_response_script: "",
        };
    }

    async function api(url, options = {}) {
        const headers = Object.assign(
            {
                "Content-Type": "application/json",
                "X-CSRFToken": BOOT.csrfToken,
            },
            options.headers || {}
        );
        const res = await fetch(url, Object.assign({}, options, { headers }));
        const data = await res.json().catch(() => ({}));
        if (!res.ok) {
            if (res.status === 402 && data.subscription_required) {
                if (data.subscription) {
                    updateSubscriptionUi(data.subscription);
                }
                openSubscriptionModal(data.error);
            }
            throw new Error(data.error || `Request failed (${res.status})`);
        }
        return data;
    }

    function showToast(msg, isError = false) {
        const el = document.getElementById("toast");
        el.textContent = msg;
        el.style.borderColor = isError ? "#ef4444" : "#34343c";
        el.classList.remove("hidden");
        clearTimeout(showToast._timer);
        showToast._timer = setTimeout(() => el.classList.add("hidden"), 3000);
    }

    function escapeHtml(str) {
        return String(str)
            .replace(/&/g, "&amp;")
            .replace(/</g, "&lt;")
            .replace(/>/g, "&gt;")
            .replace(/"/g, "&quot;");
    }

    function getActiveEnv() {
        if (!state.workspaceData) return null;
        const envs = state.workspaceData.environments || [];
        return (
            envs.find((e) => e.id === state.workspaceData.active_environment_id) ||
            envs[0] ||
            null
        );
    }

    function getActiveEnvMap() {
        const env = getActiveEnv();
        const map = {};
        if (!env) return map;
        for (const v of env.variables || []) {
            if (v.enabled) map[v.key] = v.value;
        }
        return map;
    }

    function interpolateLocal(text) {
        const map = getActiveEnvMap();
        return String(text || "").replace(/(?:\{\{|<<)\s*([A-Za-z0-9_.-]+)\s*(?:\}\}|>>)/g, (m, k) =>
            Object.prototype.hasOwnProperty.call(map, k) ? map[k] : m
        );
    }

    function isLocalhostUrl(rawUrl) {
        try {
            let s = String(rawUrl || "").trim();
            if (!s) return false;
            if (!/^[a-zA-Z][a-zA-Z0-9+.-]*:\/\//.test(s)) {
                s = "http://" + s;
            }
            const host = new URL(s).hostname.toLowerCase();
            return (
                host === "localhost" ||
                host === "127.0.0.1" ||
                host === "[::1]" ||
                host === "::1" ||
                host === "0.0.0.0" ||
                host.endsWith(".localhost")
            );
        } catch {
            return false;
        }
    }

    function shouldUseBrowserExecution(resolvedUrl) {
        const mode = document.getElementById("execModeSelect")?.value || "auto";
        if (mode === "browser") return true;
        if (mode === "server") return false;
        return isLocalhostUrl(resolvedUrl) && !isLocalhostUrl(window.location.origin);
    }

    function updateUrlPreview() {
        const raw = document.getElementById("reqUrl").value;
        const resolved = interpolateLocal(raw) || "-";
        document.getElementById("urlResolvedPreview").textContent = resolved;

        const badge = document.getElementById("execRouteBadge");
        if (badge) {
            const viaBrowser = resolved !== "-" && shouldUseBrowserExecution(resolved);
            badge.textContent = viaBrowser ? "Route: Browser / PWA (Localhost)" : "Route: Server";
            badge.classList.toggle("route-browser", viaBrowser);
        }
    }

    function applyPermissionUi() {
        document.querySelectorAll(".edit-only").forEach((el) => {
            el.disabled = !state.canEdit;
        });
    }

    async function loadWorkspaceState() {
        const data = await api(`/api/workspaces/${state.workspaceId}/state/`);
        state.workspaceData = data;
        state.canEdit = data.can_edit;
        state.isOwner = data.is_owner;
        applyPermissionUi();
        renderEnvSelector();
        renderCollections();
        renderEnvironmentsSidebar();
        renderHistory();
        renderCollectionDropdown();
        updateUrlPreview();

        if (data.subscription) {
            updateSubscriptionUi(data.subscription);
            startSubscriptionTimers();
        }

        // Restore previously open inline tabs on initial page load
        if (!state.currentRequest._initialized) {
            const restored = restoreTabsFromStorage(data);
            if (!restored) {
                const firstReq = findFirstRequest(data.collections || []);
                if (firstReq) {
                    openRequestTab(firstReq);
                } else {
                    openRequestTab(defaultRequest());
                }
            }
        } else {
            renderOpenTabsBar();
        }
    }

    function findFirstRequest(cols) {
        for (const col of cols) {
            if (col.requests && col.requests.length > 0) return col.requests[0];
            if (col.subfolders && col.subfolders.length > 0) {
                const nested = findFirstRequest(col.subfolders);
                if (nested) return nested;
            }
        }
        return null;
    }

    function renderEnvSelector() {
        const select = document.getElementById("activeEnvSelect");
        const envs = state.workspaceData.environments || [];
        const activeId = state.workspaceData.active_environment_id;
        select.innerHTML = "";
        if (envs.length === 0) {
            const opt = document.createElement("option");
            opt.value = "";
            opt.textContent = "No Environment";
            select.appendChild(opt);
            return;
        }
        for (const env of envs) {
            const opt = document.createElement("option");
            opt.value = env.id;
            opt.textContent = env.name;
            if (env.id === activeId) opt.selected = true;
            select.appendChild(opt);
        }
        select.disabled = !state.canEdit;
    }

    function renderCollectionDropdown() {
        const select = document.getElementById("reqCollectionSelect");
        const currentVal = state.currentRequest.collection_id || "";
        select.innerHTML = '<option value="">No Collection</option>';
        function appendOptions(cols, prefix) {
            for (const col of cols || []) {
                const label = prefix ? `${prefix} / ${col.name}` : col.name;
                const opt = document.createElement("option");
                opt.value = col.id;
                opt.textContent = label;
                if (String(col.id) === String(currentVal)) opt.selected = true;
                select.appendChild(opt);
                if (col.subfolders && col.subfolders.length > 0) {
                    appendOptions(col.subfolders, label);
                }
            }
        }
        appendOptions(state.workspaceData.collections || [], "");
    }

    function countRequestsRecursive(col) {
        let count = (col.requests || []).length;
        for (const sub of col.subfolders || []) {
            count += countRequestsRecursive(sub);
        }
        return count;
    }

    function filterCollectionNode(col, query) {
        if (!query) return col;
        const q = query.toLowerCase();
        const colMatches = (col.name || "").toLowerCase().includes(q);
        const matchingReqs = (col.requests || []).filter(
            (r) =>
                (r.name || "").toLowerCase().includes(q) ||
                (r.url || "").toLowerCase().includes(q) ||
                (r.method || "").toLowerCase().includes(q)
        );
        const matchingSubs = (col.subfolders || [])
            .map((sub) => filterCollectionNode(sub, query))
            .filter(Boolean);
        if (colMatches || matchingReqs.length > 0 || matchingSubs.length > 0) {
            return Object.assign({}, col, {
                requests: colMatches ? col.requests : matchingReqs,
                subfolders: colMatches ? col.subfolders : matchingSubs,
            });
        }
        return null;
    }

    function buildCollectionBlock(col, isSubfolder = false) {
        const block = document.createElement("div");
        block.className = isSubfolder ? "collection-block subfolder-block" : "collection-block";

        const isCollapsed = !state.searchQuery && !state.expandedFolders.has(col.id);
        const totalReqs = countRequestsRecursive(col);

        const header = document.createElement("div");
        header.className = "collection-header";
        header.innerHTML = `
            <span class="collection-title">
                <span class="folder-toggle">${isCollapsed ? "&#9654;" : "&#9660;"}</span>
                &#128193; ${escapeHtml(col.name)}
                <span class="folder-count">(${totalReqs})</span>
            </span>
            <div class="col-menu-wrap">
                <button type="button" class="col-menu-trigger" title="Collection Actions" aria-label="Collection Actions">&#8942;</button>
                <div class="col-dropdown-menu hidden">
                    ${state.canEdit ? `<button type="button" class="col-menu-item act-add-req">+ New Request</button>` : ""}
                    <button type="button" class="col-menu-item act-export-col">&#8681; Export JSON</button>
                    ${state.isOwner ? `<button type="button" class="col-menu-item is-danger act-del-col">&times; Delete Collection</button>` : ""}
                </div>
            </div>
        `;
        header.addEventListener("click", () => {
            closeAllCollectionMenus();
            if (state.expandedFolders.has(col.id)) {
                state.expandedFolders.delete(col.id);
            } else {
                state.expandedFolders.add(col.id);
            }
            renderCollections();
        });

        const menuWrap = header.querySelector(".col-menu-wrap");
        const menuTrigger = header.querySelector(".col-menu-trigger");
        const menuDropdown = header.querySelector(".col-dropdown-menu");

        menuTrigger.addEventListener("click", (e) => {
            e.stopPropagation();
            const wasHidden = menuDropdown.classList.contains("hidden");
            closeAllCollectionMenus();
            if (wasHidden) {
                menuDropdown.classList.remove("hidden");
            }
        });
        menuWrap.addEventListener("click", (e) => e.stopPropagation());

        menuDropdown.querySelector(".act-export-col").addEventListener("click", (e) => {
            e.stopPropagation();
            closeAllCollectionMenus();
            openExportModal(col);
        });

        if (state.canEdit) {
            menuDropdown.querySelector(".act-add-req").addEventListener("click", (e) => {
                e.stopPropagation();
                closeAllCollectionMenus();
                state.expandedFolders.add(col.id);
                const fresh = defaultRequest();
                fresh.collection_id = col.id;
                openRequestTab(fresh, { forceNew: true });
                renderCollections();
                document.getElementById("reqName").focus();
            });
        }

        if (state.isOwner) {
            menuDropdown.querySelector(".act-del-col").addEventListener("click", (e) => {
                e.stopPropagation();
                closeAllCollectionMenus();
                openDeleteConfirm({
                    title: "Delete Collection",
                    message: `Are you sure you want to delete collection "${col.name}" and all nested folders/requests? This cannot be undone.`,
                    onConfirm: async () => {
                        await api(
                            `/api/workspaces/${state.workspaceId}/collections/${col.id}/delete/`,
                            { method: "POST" }
                        );
                        await loadWorkspaceState();
                        showToast("Collection deleted");
                    },
                });
            });
        }
        block.appendChild(header);

        const childrenWrap = document.createElement("div");
        childrenWrap.className = isCollapsed ? "collection-children collapsed" : "collection-children";

        for (const sub of col.subfolders || []) {
            childrenWrap.appendChild(buildCollectionBlock(sub, true));
        }
        for (const req of col.requests || []) {
            childrenWrap.appendChild(buildRequestTreeItem(req));
        }
        block.appendChild(childrenWrap);
        return block;
    }

    function renderCollections() {
        const container = document.getElementById("collectionsTree");
        container.innerHTML = "";
        const rawCols = state.workspaceData.collections || [];
        const q = state.searchQuery.trim().toLowerCase();
        const cols = rawCols
            .map((c) => filterCollectionNode(c, q))
            .filter(Boolean);
        const loose = (state.workspaceData.loose_requests || []).filter((r) => {
            if (!q) return true;
            return (
                (r.name || "").toLowerCase().includes(q) ||
                (r.url || "").toLowerCase().includes(q)
            );
        });

        for (const col of cols) {
            container.appendChild(buildCollectionBlock(col, false));
        }

        if (loose.length > 0) {
            const looseBlock = document.createElement("div");
            looseBlock.className = "collection-block";
            const header = document.createElement("div");
            header.className = "collection-header";
            header.innerHTML = `<span class="collection-title">Unorganized Requests</span>`;
            looseBlock.appendChild(header);
            for (const req of loose) {
                looseBlock.appendChild(buildRequestTreeItem(req));
            }
            container.appendChild(looseBlock);
        }

        if (cols.length === 0 && loose.length === 0) {
            container.innerHTML = `<div class="muted-text" style="padding:12px;">${q ? "No matching requests." : "No saved requests yet."}</div>`;
        }
    }

    function buildRequestTreeItem(req) {
        const item = document.createElement("div");
        item.className =
            "request-item" + (state.currentRequest.id === req.id ? " active" : "");
        item.innerHTML = `
            <span class="method-badge badge-${escapeHtml(req.method)}">${escapeHtml(req.method)}</span>
            <span class="request-item-name">${escapeHtml(req.name)}</span>
            ${state.isOwner ? `<button class="icon-btn" title="Delete Request">&times;</button>` : ""}
        `;
        item.addEventListener("click", () => openRequestTab(req));
        if (state.isOwner) {
            item.querySelector(".icon-btn").addEventListener("click", (e) => {
                e.stopPropagation();
                openDeleteConfirm({
                    title: "Delete Request",
                    message: `Are you sure you want to delete request "${req.name}"? This cannot be undone.`,
                    onConfirm: async () => {
                        await api(
                            `/api/workspaces/${state.workspaceId}/requests/${req.id}/delete/`,
                            { method: "POST" }
                        );
                        const openTab = state.openTabs.find((t) => t.request.id === req.id);
                        if (openTab) {
                            closeTab(openTab.tabKey);
                        }
                        await loadWorkspaceState();
                        showToast("Request deleted");
                    },
                });
            });
        }
        return item;
    }

    function renderEnvironmentsSidebar() {
        const container = document.getElementById("environmentsList");
        container.innerHTML = "";
        const envs = state.workspaceData.environments || [];
        const activeId = state.workspaceData.active_environment_id;

        for (const env of envs) {
            const isActive = env.id === activeId;
            const card = document.createElement("div");
            card.className = "env-card" + (isActive ? " active-env" : "");
            const varsHtml = (env.variables || [])
                .map((v) => {
                    const shownVal = v.is_secret && v.value ? "••••••••" : v.value || "(empty)";
                    return `<div class="env-var-chip"><span>${escapeHtml(v.key)}</span><span>${escapeHtml(shownVal)}</span></div>`;
                })
                .join("");

            card.innerHTML = `
                <div class="env-card-head">
                    <strong>${escapeHtml(env.name)}${isActive ? " (Active)" : ""}</strong>
                    <div>
                        ${!isActive && state.canEdit ? `<button class="btn btn-xs btn-ghost btn-activate-env">Use</button>` : ""}
                        <button class="btn btn-xs btn-secondary btn-edit-env">${state.canEdit ? "Edit" : "View"}</button>
                    </div>
                </div>
                <div class="env-vars-preview">${varsHtml || "<span class='muted-text'>No variables</span>"}</div>
            `;

            const activateBtn = card.querySelector(".btn-activate-env");
            if (activateBtn) {
                activateBtn.addEventListener("click", () => activateEnvironment(env.id));
            }
            card.querySelector(".btn-edit-env").addEventListener("click", () =>
                openEnvModal(env.id)
            );
            container.appendChild(card);
        }
    }

    function renderHistory() {
        const container = document.getElementById("historyList");
        container.innerHTML = "";
        const items = state.workspaceData.history || [];
        if (items.length === 0) {
            container.innerHTML = `<div class="muted-text" style="padding:12px;">No history yet.</div>`;
            return;
        }
        for (const h of items) {
            const el = document.createElement("div");
            el.className = "history-item";
            const statusClass =
                h.status_code >= 200 && h.status_code < 300
                    ? "status-ok"
                    : h.status_code >= 400
                    ? "status-err"
                    : "status-warn";
            el.innerHTML = `
                <div class="history-top">
                    <span class="method-badge badge-${escapeHtml(h.method)}">${escapeHtml(h.method)}</span>
                    <span class="stat-pill ${statusClass}">${h.status_code || "ERR"}</span>
                </div>
                <div class="history-url">${escapeHtml(h.resolved_url)}</div>
                <div class="muted-text" style="margin-top:4px;">${h.response_time_ms || 0} ms &bull; by ${escapeHtml(h.executed_by)}</div>
            `;
            el.addEventListener("click", async () => {
                try {
                    const detail = await api(
                        `/api/workspaces/${state.workspaceId}/history/${h.id}/`
                    );
                    renderResponse({
                        ok: !detail.error,
                        error: detail.error,
                        status_code: detail.status_code,
                        status_text: "",
                        response_time_ms: detail.response_time_ms,
                        response_size_bytes: detail.response_size_bytes,
                        content_type: detail.content_type,
                        detected_format: (detail.content_type || "").toLowerCase().includes("html")
                            ? "html"
                            : (detail.content_type || "").toLowerCase().includes("json")
                            ? "json"
                            : "text",
                        response_headers: detail.response_headers,
                        response_body: detail.response_body,
                        pretty_body: tryPrettyJson(detail.response_body),
                        script_logs: detail.script_logs,
                    });
                } catch (err) {
                    showToast(err.message, true);
                }
            });
            container.appendChild(el);
        }
    }

    function tryPrettyJson(text) {
        try {
            return JSON.stringify(JSON.parse(text), null, 2);
        } catch {
            return text || "";
        }
    }

    function getTabsStorageKey() {
        return `agpm_tabs_ws_${state.workspaceId}`;
    }

    function compactTabResponse(resp) {
        if (!resp || typeof resp !== "object") return null;
        const body = String(resp.response_body || "");
        if (body.length > 60000) {
            return Object.assign({}, resp, {
                response_body: body.slice(0, 60000),
                pretty_body: String(resp.pretty_body || "").slice(0, 60000),
            });
        }
        return resp;
    }

    function saveTabsToStorage() {
        try {
            const payload = {
                activeTabKey: state.activeTabKey,
                tabs: state.openTabs.map((t) => ({
                    tabKey: t.tabKey,
                    dirty: Boolean(t.dirty),
                    request: t.request,
                    response: compactTabResponse(t.response),
                })),
            };
            localStorage.setItem(getTabsStorageKey(), JSON.stringify(payload));
        } catch {
            // Ignore quota errors cleanly
        }
    }

    function indexAllRequests(data) {
        const map = {};
        function walkCols(cols) {
            for (const c of cols || []) {
                for (const r of c.requests || []) {
                    map[r.id] = r;
                }
                walkCols(c.subfolders || []);
            }
        }
        walkCols(data.collections || []);
        for (const r of data.loose_requests || []) {
            map[r.id] = r;
        }
        return map;
    }

    function restoreTabsFromStorage(data) {
        try {
            const raw = localStorage.getItem(getTabsStorageKey());
            if (!raw) return false;
            const parsed = JSON.parse(raw);
            if (!parsed || !Array.isArray(parsed.tabs) || parsed.tabs.length === 0) {
                return false;
            }
            const reqMap = indexAllRequests(data);
            const restoredTabs = [];
            for (const savedTab of parsed.tabs) {
                if (!savedTab || !savedTab.request) continue;
                const reqId = savedTab.request.id;
                let reqObj = savedTab.request;
                let respObj = savedTab.response || null;
                if (reqId) {
                    if (!reqMap[reqId]) continue; // Request was deleted on server
                    if (!savedTab.dirty) {
                        reqObj = JSON.parse(JSON.stringify(reqMap[reqId]));
                        if (!respObj && reqObj.last_response && (reqObj.last_response.status_code != null || reqObj.last_response.response_body)) {
                            respObj = JSON.parse(JSON.stringify(reqObj.last_response));
                        }
                    }
                }
                restoredTabs.push({
                    tabKey: savedTab.tabKey || makeTabKey(reqObj),
                    request: reqObj,
                    response: respObj,
                    dirty: Boolean(savedTab.dirty),
                });
            }
            if (restoredTabs.length === 0) return false;

            state.openTabs = restoredTabs;
            const matchActive = restoredTabs.find((t) => t.tabKey === parsed.activeTabKey);
            const target = matchActive || restoredTabs[0];
            state.activeTabKey = target.tabKey;
            applyTabToEditor(target);
            return true;
        } catch {
            return false;
        }
    }

    function makeTabKey(req) {
        if (req && req.id) return `req_${req.id}`;
        return `new_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`;
    }

    function getActiveTab() {
        return state.openTabs.find((t) => t.tabKey === state.activeTabKey) || null;
    }

    function syncActiveTabFromEditor() {
        const tab = getActiveTab();
        if (!tab || !state.currentRequest._initialized) return;
        const snap = collectEditorPayload();
        tab.request = Object.assign({}, tab.request, snap, {
            id: state.currentRequest.id,
            _initialized: true,
        });
        tab.response = state.lastResponse ? JSON.parse(JSON.stringify(state.lastResponse)) : null;
        saveTabsToStorage();
    }

    function markActiveTabDirty() {
        const tab = getActiveTab();
        if (!tab) return;
        tab.dirty = true;
        tab.request.name = document.getElementById("reqName").value.trim() || "Untitled Request";
        tab.request.method = document.getElementById("reqMethod").value;
        syncActiveTabFromEditor();
        renderOpenTabsBar();
    }

    function renderOpenTabsBar() {
        const bar = document.getElementById("openTabsBar");
        if (!bar) return;
        bar.innerHTML = "";
        for (const tab of state.openTabs) {
            const isActive = tab.tabKey === state.activeTabKey;
            const method = tab.request.method || "GET";
            const pill = document.createElement("div");
            pill.className = "open-tab-pill" + (isActive ? " active" : "");
            pill.title = tab.request.name || "Untitled Request";
            pill.innerHTML = `
                <span class="open-tab-method method-${escapeHtml(method)}">${escapeHtml(method)}</span>
                <span class="open-tab-title">${escapeHtml(tab.request.name || "Untitled Request")}</span>
                ${tab.dirty ? `<span class="open-tab-dirty" title="Unsaved changes">&bull;</span>` : ""}
                <button type="button" class="open-tab-close" title="Close Tab">&times;</button>
            `;
            pill.addEventListener("click", () => switchToTab(tab.tabKey));
            pill.querySelector(".open-tab-close").addEventListener("click", (e) => {
                e.stopPropagation();
                closeTab(tab.tabKey);
            });
            bar.appendChild(pill);
            if (isActive) {
                pill.scrollIntoView({ block: "nearest", inline: "nearest" });
            }
        }
    }

    function applyTabToEditor(tab) {
        const reqCopy = JSON.parse(JSON.stringify(tab.request));
        if (tab.response) {
            reqCopy.last_response = tab.response;
        }
        loadRequestIntoEditor(reqCopy);
        renderOpenTabsBar();
        saveTabsToStorage();
    }

    function openRequestTab(req, options = {}) {
        syncActiveTabFromEditor();
        if (req && req.id && !options.forceNew) {
            const existing = state.openTabs.find((t) => t.request.id === req.id);
            if (existing) {
                state.activeTabKey = existing.tabKey;
                applyTabToEditor(existing);
                return;
            }
        }
        const reqCopy = JSON.parse(JSON.stringify(req));
        const hasResp =
            reqCopy.last_response &&
            typeof reqCopy.last_response === "object" &&
            ((reqCopy.last_response.status_code !== undefined && reqCopy.last_response.status_code !== null) ||
                reqCopy.last_response.response_body ||
                reqCopy.last_response.error);
        const tab = {
            tabKey: makeTabKey(reqCopy),
            request: reqCopy,
            response: hasResp ? JSON.parse(JSON.stringify(reqCopy.last_response)) : null,
            dirty: false,
        };
        state.openTabs.push(tab);
        state.activeTabKey = tab.tabKey;
        applyTabToEditor(tab);
    }

    function switchToTab(tabKey) {
        if (tabKey === state.activeTabKey) return;
        syncActiveTabFromEditor();
        const target = state.openTabs.find((t) => t.tabKey === tabKey);
        if (!target) return;
        state.activeTabKey = tabKey;
        applyTabToEditor(target);
    }

    function closeTab(tabKey) {
        const idx = state.openTabs.findIndex((t) => t.tabKey === tabKey);
        if (idx === -1) return;
        state.openTabs.splice(idx, 1);
        if (state.openTabs.length === 0) {
            state.activeTabKey = null;
            openRequestTab(defaultRequest(), { forceNew: true });
            return;
        }
        if (tabKey === state.activeTabKey) {
            const nextTab = state.openTabs[Math.min(idx, state.openTabs.length - 1)];
            state.activeTabKey = nextTab.tabKey;
            applyTabToEditor(nextTab);
        } else {
            renderOpenTabsBar();
            saveTabsToStorage();
        }
    }

    function loadRequestIntoEditor(req) {
        state.currentRequest = JSON.parse(JSON.stringify(req));
        state.currentRequest._initialized = true;

        document.getElementById("reqName").value = state.currentRequest.name || "Untitled Request";
        const methodSelect = document.getElementById("reqMethod");
        methodSelect.value = state.currentRequest.method || "GET";
        updateMethodColor();

        document.getElementById("reqUrl").value = state.currentRequest.url || "";
        renderCollectionDropdown();
        renderKvTable("params", state.currentRequest.params || []);
        renderKvTable("headers", state.currentRequest.headers || []);
        renderKvTable("bodyForm", state.currentRequest.body_form || []);

        const authType = state.currentRequest.auth_type || "none";
        document.getElementById("authTypeSelect").value = authType;
        document.getElementById("bearerTokenInput").value =
            (state.currentRequest.auth_config || {}).token || "";
        document.getElementById("basicUserInput").value =
            (state.currentRequest.auth_config || {}).username || "";
        document.getElementById("basicPassInput").value =
            (state.currentRequest.auth_config || {}).password || "";
        toggleAuthBoxes();

        const bodyType = state.currentRequest.body_type || "none";
        const radio = document.querySelector(`input[name="bodyType"][value="${bodyType}"]`);
        if (radio) radio.checked = true;
        document.getElementById("bodyRawFormat").value =
            state.currentRequest.body_raw_format || "json";
        document.getElementById("bodyRawInput").value = state.currentRequest.body_raw || "";
        toggleBodyBoxes();

        document.getElementById("preScriptInput").value =
            state.currentRequest.pre_request_script || "";
        document.getElementById("postScriptInput").value =
            state.currentRequest.post_response_script || "";

        const savedResp = state.currentRequest.last_response;
        if (
            savedResp &&
            typeof savedResp === "object" &&
            ((savedResp.status_code !== undefined && savedResp.status_code !== null) ||
                savedResp.response_body ||
                savedResp.error)
        ) {
            renderResponse(savedResp);
        } else {
            clearResponseViewer();
        }

        updateUrlPreview();
        renderCollections();
    }

    function clearResponseViewer() {
        state.lastResponse = null;
        document.getElementById("responsePlaceholder").classList.remove("hidden");
        document.getElementById("responseStats").classList.add("hidden");
        document.getElementById("responseCodeView").classList.add("hidden");
        document.getElementById("responseCodeView").textContent = "";
        document.getElementById("responseHtmlFrame").classList.add("hidden");
        document.getElementById("responseHtmlFrame").srcdoc = "";
        document.querySelector("#respHeadersTable tbody").innerHTML = "";
        document.getElementById("respHeadersCount").textContent = "";
        document.getElementById("respLogsCount").textContent = "";
        document.getElementById("scriptLogsBox").textContent = "No script output yet.";
        document.getElementById("envUpdatedBadge").classList.add("hidden");
        setResponseViewMode("pretty");
    }

    function collectEditorPayload() {
        const bodyType =
            document.querySelector('input[name="bodyType"]:checked')?.value || "none";
        const authType = document.getElementById("authTypeSelect").value;
        const collectionVal = document.getElementById("reqCollectionSelect").value;

        return {
            id: state.currentRequest.id,
            request_id: state.currentRequest.id,
            collection_id: collectionVal ? Number(collectionVal) : null,
            name: document.getElementById("reqName").value.trim() || "Untitled Request",
            method: document.getElementById("reqMethod").value,
            url: document.getElementById("reqUrl").value,
            params: readKvTable("params"),
            headers: readKvTable("headers"),
            auth_type: authType,
            auth_config:
                authType === "bearer"
                    ? { token: document.getElementById("bearerTokenInput").value }
                    : authType === "basic"
                    ? {
                          username: document.getElementById("basicUserInput").value,
                          password: document.getElementById("basicPassInput").value,
                      }
                    : {},
            body_type: bodyType,
            body_raw_format: document.getElementById("bodyRawFormat").value,
            body_raw: document.getElementById("bodyRawInput").value,
            body_form: readKvTable("bodyForm"),
            pre_request_script: document.getElementById("preScriptInput").value,
            post_response_script: document.getElementById("postScriptInput").value,
            last_response: state.lastResponse
                ? {
                      ok: state.lastResponse.ok !== false,
                      error: state.lastResponse.error || "",
                      status_code: state.lastResponse.status_code ?? null,
                      status_text: state.lastResponse.status_text || "",
                      response_time_ms: state.lastResponse.response_time_ms ?? null,
                      response_size_bytes: state.lastResponse.response_size_bytes ?? null,
                      content_type: state.lastResponse.content_type || "",
                      detected_format: state.lastResponse.detected_format || "text",
                      response_headers: state.lastResponse.response_headers || {},
                      response_body: state.lastResponse.response_body || "",
                      pretty_body: state.lastResponse.pretty_body || "",
                      script_logs: state.lastResponse.script_logs || [],
                  }
                : null,
            environment_id: state.workspaceData?.active_environment_id || null,
        };
    }

    function getTableContainer(kind) {
        if (kind === "params") return document.getElementById("paramsTable");
        if (kind === "headers") return document.getElementById("headersTable");
        return document.getElementById("bodyFormTable");
    }

    function renderKvTable(kind, rows) {
        const container = getTableContainer(kind);
        container.innerHTML = "";
        const items = rows.length ? rows : [{ key: "", value: "", enabled: true }];
        for (const row of items) {
            appendKvRow(container, row);
        }
        updateKvCounts();
    }

    function appendKvRow(container, row = { key: "", value: "", enabled: true }) {
        const div = document.createElement("div");
        div.className = "kv-row";
        div.innerHTML = `
            <input type="checkbox" ${row.enabled !== false ? "checked" : ""}>
            <input type="text" class="kv-key" placeholder="Key" value="${escapeHtml(row.key || "")}">
            <input type="text" class="kv-val" placeholder="Value (supports {{var}})" value="${escapeHtml(row.value || "")}">
            <button type="button" class="icon-btn" title="Remove">&times;</button>
        `;
        div.querySelector(".icon-btn").addEventListener("click", () => {
            div.remove();
            updateKvCounts();
        });
        div.querySelector(".kv-key").addEventListener("input", updateKvCounts);
        container.appendChild(div);
    }

    window.addKvRow = function (kind) {
        appendKvRow(getTableContainer(kind));
        updateKvCounts();
    };

    function readKvTable(kind) {
        const rows = [];
        getTableContainer(kind)
            .querySelectorAll(".kv-row")
            .forEach((rowEl) => {
                const enabled = rowEl.querySelector('input[type="checkbox"]').checked;
                const key = rowEl.querySelector(".kv-key").value;
                const value = rowEl.querySelector(".kv-val").value;
                if (key.trim() || value.trim()) {
                    rows.push({ key, value, enabled });
                }
            });
        return rows;
    }

    function updateKvCounts() {
        const pCount = readKvTable("params").filter((r) => r.enabled).length;
        const hCount = readKvTable("headers").filter((r) => r.enabled).length;
        document.getElementById("paramsCount").textContent = pCount ? `(${pCount})` : "";
        document.getElementById("headersCount").textContent = hCount ? `(${hCount})` : "";
    }

    function updateMethodColor() {
        const sel = document.getElementById("reqMethod");
        sel.className = `method-select method-${sel.value}`;
    }

    function toggleAuthBoxes() {
        const val = document.getElementById("authTypeSelect").value;
        document.getElementById("authNoneBox").classList.toggle("hidden", val !== "none");
        document.getElementById("authBearerBox").classList.toggle("hidden", val !== "bearer");
        document.getElementById("authBasicBox").classList.toggle("hidden", val !== "basic");
    }

    function toggleBodyBoxes() {
        const val =
            document.querySelector('input[name="bodyType"]:checked')?.value || "none";
        document.getElementById("bodyNoneBox").classList.toggle("hidden", val !== "none");
        document.getElementById("bodyRawBox").classList.toggle("hidden", val !== "raw");
        document
            .getElementById("bodyRawFormat")
            .classList.toggle("hidden", val !== "raw");
        document
            .getElementById("btnFormatJsonBody")
            .classList.toggle("hidden", val !== "raw");
        document
            .getElementById("bodyFormBox")
            .classList.toggle("hidden", val !== "urlencoded" && val !== "formdata");
    }

    function highlightJson(jsonStr) {
        return String(jsonStr || "").replace(
            /("(?:\\u[a-zA-Z0-9]{4}|\\[^u]|[^\\"])*"(?:\s*:)?|\b(?:true|false|null)\b|-?\d+(?:\.\d*)?(?:[eE][+\-]?\d+)?|[&<>])/g,
            function (match) {
                if (match === "&") return "&amp;";
                if (match === "<") return "&lt;";
                if (match === ">") return "&gt;";
                let cls = "json-number";
                if (match.startsWith('"')) {
                    cls = /:\s*$/.test(match) ? "json-key" : "json-string";
                } else if (match === "true" || match === "false") {
                    cls = "json-boolean";
                } else if (match === "null") {
                    cls = "json-null";
                }
                return `<span class="${cls}">${escapeHtml(match)}</span>`;
            }
        );
    }

    function formatPrettyJsonClient(rawText) {
        const cleaned = String(rawText || "").replace(/^\uFEFF/, "").trim();
        if (!cleaned) return null;
        if (!cleaned.startsWith("{") && !cleaned.startsWith("[")) return null;
        try {
            return JSON.stringify(JSON.parse(cleaned), null, 2);
        } catch {
            return null;
        }
    }

    function renderResponse(res) {
        state.lastResponse = res;
        document.getElementById("responsePlaceholder").classList.add("hidden");
        document.getElementById("responseStats").classList.remove("hidden");

        const statStatus = document.getElementById("statStatus");
        if (res.error) {
            statStatus.textContent = "ERROR";
            statStatus.className = "stat-pill status-err";
        } else {
            const code = res.status_code || 0;
            statStatus.textContent = `${code} ${res.status_text || ""}`.trim();
            statStatus.className =
                "stat-pill " +
                (code >= 200 && code < 300
                    ? "status-ok"
                    : code >= 400
                    ? "status-err"
                    : "status-warn");
        }

        document.getElementById("statTime").textContent = `${res.response_time_ms || 0} ms`;
        const kb = ((res.response_size_bytes || 0) / 1024).toFixed(2);
        document.getElementById("statSize").textContent = `${kb} KB`;
        document.getElementById("statFormat").textContent = (
            res.detected_format || "text"
        ).toUpperCase();

        // Headers table
        const tbody = document.querySelector("#respHeadersTable tbody");
        tbody.innerHTML = "";
        const respHeaders = res.response_headers || {};
        const headerKeys = Object.keys(respHeaders);
        document.getElementById("respHeadersCount").textContent = headerKeys.length
            ? `(${headerKeys.length})`
            : "";
        for (const k of headerKeys) {
            const tr = document.createElement("tr");
            tr.innerHTML = `<td><code>${escapeHtml(k)}</code></td><td>${escapeHtml(respHeaders[k])}</td>`;
            tbody.appendChild(tr);
        }

        // Script logs
        const logs = res.script_logs || [];
        document.getElementById("respLogsCount").textContent = logs.length
            ? `(${logs.length})`
            : "";
        document.getElementById("scriptLogsBox").textContent = logs.length
            ? logs.join("\n")
            : "No script output.";

        // Env update indicator
        const envBadge = document.getElementById("envUpdatedBadge");
        envBadge.classList.toggle("hidden", !(res.env_updates && res.env_updates.length > 0));

        // Always select Pretty by default when rendering a response
        setResponseViewMode("pretty");
    }

    function setResponseViewMode(mode) {
        state.respViewMode = mode;
        document.querySelectorAll(".resp-mode-btn").forEach((btn) => {
            const isTarget = btn.dataset.respMode === mode;
            btn.classList.toggle("active", isTarget);
            btn.classList.toggle("btn-secondary", isTarget);
            btn.classList.toggle("btn-ghost", !isTarget);
        });

        const codeView = document.getElementById("responseCodeView");
        const iframe = document.getElementById("responseHtmlFrame");
        const res = state.lastResponse;
        if (!res) return;

        if (res.error) {
            iframe.classList.add("hidden");
            codeView.classList.remove("hidden");
            codeView.textContent = `Request Error:\n${res.error}`;
            return;
        }

        if (mode === "preview") {
            codeView.classList.add("hidden");
            iframe.classList.remove("hidden");
            iframe.srcdoc = res.response_body || "<p>Empty response</p>";
        } else if (mode === "raw") {
            iframe.classList.add("hidden");
            codeView.classList.remove("hidden");
            codeView.textContent = res.response_body || "";
        } else {
            iframe.classList.add("hidden");
            codeView.classList.remove("hidden");
            const rawCandidate = res.pretty_body || res.response_body || "";
            const prettyJson = formatPrettyJsonClient(rawCandidate);
            if (prettyJson !== null) {
                codeView.innerHTML = highlightJson(prettyJson);
            } else if (res.detected_format === "json") {
                codeView.innerHTML = highlightJson(rawCandidate);
            } else {
                codeView.textContent = rawCandidate;
            }
        }
    }

    async function executeViaBrowser(payload) {
        const prep = await api(`/api/workspaces/${state.workspaceId}/execute/prepare/`, {
            method: "POST",
            body: JSON.stringify(payload),
        });

        const headers = Object.assign({}, prep.headers || {});
        const fetchOpts = {
            method: prep.method,
            headers,
        };

        if (prep.method !== "GET" && prep.method !== "HEAD") {
            if (prep.body_type === "raw" || prep.body_type === "urlencoded") {
                fetchOpts.body = prep.body_text || "";
            } else if (prep.body_type === "formdata") {
                for (const k of Object.keys(headers)) {
                    if (k.toLowerCase() === "content-type") delete headers[k];
                }
                const fd = new FormData();
                for (const [fk, fv] of prep.form_fields || []) {
                    fd.append(fk, fv);
                }
                fetchOpts.body = fd;
            }
        }

        const t0 = performance.now();
        let statusCode = null;
        const respHeaders = {};
        let respText = "";
        let fetchError = "";

        try {
            const resp = await fetch(prep.url, fetchOpts);
            statusCode = resp.status;
            resp.headers.forEach((v, k) => {
                respHeaders[k] = v;
            });
            respText = await resp.text();
        } catch (err) {
            fetchError =
                `Browser fetch failed (${err.message}). Ensure your localhost server at ${prep.url} is running and allows CORS, or run AGPostMAster locally.`;
        }

        const elapsedMs = Math.round(performance.now() - t0);
        return api(`/api/workspaces/${state.workspaceId}/execute/finalize/`, {
            method: "POST",
            body: JSON.stringify({
                request_id: payload.request_id,
                method: prep.method,
                resolved_url: prep.url,
                request_headers: prep.headers,
                status_code: statusCode,
                response_headers: respHeaders,
                response_body: respText,
                response_time_ms: elapsedMs,
                error: fetchError,
                post_response_script: payload.post_response_script,
                environment_id: prep.environment_id,
                pre_logs: prep.script_logs || [],
                pre_env_updates: prep.env_updates || [],
            }),
        });
    }

    async function sendCurrentRequest() {
        const btn = document.getElementById("btnSendRequest");
        btn.disabled = true;
        btn.textContent = "Sending...";
        try {
            const payload = collectEditorPayload();
            const resolvedPreview = interpolateLocal(payload.url);
            const res = shouldUseBrowserExecution(resolvedPreview)
                ? await executeViaBrowser(payload)
                : await api(`/api/workspaces/${state.workspaceId}/execute/`, {
                      method: "POST",
                      body: JSON.stringify(payload),
                  });
            if (res.active_environment && state.workspaceData) {
                const idx = state.workspaceData.environments.findIndex(
                    (e) => e.id === res.active_environment.id
                );
                if (idx !== -1) {
                    state.workspaceData.environments[idx] = res.active_environment;
                }
                renderEnvironmentsSidebar();
                updateUrlPreview();
            }
            renderResponse(res);
            const activeTab = getActiveTab();
            if (activeTab) {
                activeTab.response = JSON.parse(JSON.stringify(res));
                saveTabsToStorage();
            }
            // Refresh history silently
            const refreshed = await api(`/api/workspaces/${state.workspaceId}/state/`);
            state.workspaceData.history = refreshed.history;
            renderHistory();
            if (res.env_updates && res.env_updates.length > 0) {
                showToast(
                    `Updated ${res.env_updates.length} variable(s) in workspace environment`
                );
            }
        } catch (err) {
            showToast(err.message, true);
        } finally {
            btn.disabled = false;
            btn.textContent = "Send";
        }
    }

    async function saveCurrentRequest() {
        if (!state.canEdit) return;
        try {
            const payload = collectEditorPayload();
            const res = await api(`/api/workspaces/${state.workspaceId}/requests/save/`, {
                method: "POST",
                body: JSON.stringify(payload),
            });
            state.currentRequest = res.request;
            state.currentRequest._initialized = true;
            const activeTab = getActiveTab();
            if (activeTab) {
                const newKey = `req_${res.request.id}`;
                // Remove duplicate tab with same saved ID if another existed
                state.openTabs = state.openTabs.filter(
                    (t) => t === activeTab || t.tabKey !== newKey
                );
                activeTab.tabKey = newKey;
                activeTab.request = JSON.parse(JSON.stringify(res.request));
                activeTab.dirty = false;
                state.activeTabKey = newKey;
                renderOpenTabsBar();
                saveTabsToStorage();
            }
            if (res.request.collection_id) {
                state.expandedFolders.add(res.request.collection_id);
            }
            await loadWorkspaceState();
            showToast("Request saved");
        } catch (err) {
            showToast(err.message, true);
        }
    }

    async function activateEnvironment(envId) {
        if (!state.canEdit || !envId) return;
        try {
            await api(
                `/api/workspaces/${state.workspaceId}/environments/${envId}/activate/`,
                { method: "POST" }
            );
            state.workspaceData.active_environment_id = Number(envId);
            renderEnvSelector();
            renderEnvironmentsSidebar();
            updateUrlPreview();
            showToast("Active workspace environment switched");
        } catch (err) {
            showToast(err.message, true);
        }
    }

    function openEnvModal(envId) {
        const targetId = envId || state.workspaceData?.active_environment_id;
        const env = (state.workspaceData?.environments || []).find(
            (e) => e.id === Number(targetId)
        );
        if (!env) {
            openModal("modalCreateEnv");
            return;
        }
        state.editingEnvId = env.id;
        document.getElementById("modalEnvName").value = env.name;
        document.getElementById("modalEnvName").disabled = !state.canEdit;
        const tbody = document.querySelector("#envVarsTable tbody");
        tbody.innerHTML = "";
        for (const v of env.variables || []) {
            appendEnvVarRow(v);
        }
        if ((env.variables || []).length === 0) {
            appendEnvVarRow({ key: "base_url", value: "", enabled: true, is_secret: false });
        }
        openModal("modalEditEnv");
    }

    function appendEnvVarRow(v = { key: "", value: "", enabled: true, is_secret: false }) {
        const tbody = document.querySelector("#envVarsTable tbody");
        const tr = document.createElement("tr");
        tr.innerHTML = `
            <td><input type="checkbox" class="ev-enabled" ${v.enabled !== false ? "checked" : ""} ${!state.canEdit ? "disabled" : ""}></td>
            <td><input type="text" class="text-input ev-key" placeholder="e.g. base_url" value="${escapeHtml(v.key || "")}" ${!state.canEdit ? "disabled" : ""}></td>
            <td><input type="text" class="text-input ev-val" placeholder="Value" value="${escapeHtml(v.value || "")}" ${!state.canEdit ? "disabled" : ""}></td>
            <td style="text-align:center;"><input type="checkbox" class="ev-secret" ${v.is_secret ? "checked" : ""} ${!state.canEdit ? "disabled" : ""}></td>
            <td>${state.canEdit ? `<button type="button" class="icon-btn">&times;</button>` : ""}</td>
        `;
        const delBtn = tr.querySelector(".icon-btn");
        if (delBtn) delBtn.addEventListener("click", () => tr.remove());
        tbody.appendChild(tr);
    }

    async function saveEnvModal() {
        if (!state.canEdit || !state.editingEnvId) return;
        const variables = [];
        document.querySelectorAll("#envVarsTable tbody tr").forEach((tr) => {
            const key = tr.querySelector(".ev-key").value.trim();
            if (!key) return;
            variables.push({
                enabled: tr.querySelector(".ev-enabled").checked,
                key,
                value: tr.querySelector(".ev-val").value,
                is_secret: tr.querySelector(".ev-secret").checked,
            });
        });
        try {
            const name = document.getElementById("modalEnvName").value.trim();
            await api(
                `/api/workspaces/${state.workspaceId}/environments/${state.editingEnvId}/variables/save/`,
                {
                    method: "POST",
                    body: JSON.stringify({ name, variables }),
                }
            );
            closeModal("modalEditEnv");
            await loadWorkspaceState();
            showToast("Workspace environment saved");
        } catch (err) {
            showToast(err.message, true);
        }
    }

    async function openShareModal() {
        renderMembersTable(state.workspaceData?.members || []);
        openModal("modalShareWorkspace");
    }

    function renderMembersTable(members) {
        const tbody = document.querySelector("#membersTable tbody");
        tbody.innerHTML = "";
        for (const m of members) {
            const tr = document.createElement("tr");
            let roleCell = `<span class="role-badge role-${m.role}">${m.role.toUpperCase()}</span>`;
            let actionCell = `<span class="muted-text">-</span>`;

            if (!m.is_owner && state.isOwner) {
                roleCell = `
                    <select class="select-dark select-xs member-role-sel">
                        <option value="edit" ${m.role === "edit" ? "selected" : ""}>Edit</option>
                        <option value="view" ${m.role === "view" ? "selected" : ""}>View</option>
                    </select>
                `;
                actionCell = `<button type="button" class="btn btn-xs btn-danger-ghost btn-remove-member">Remove</button>`;
            }

            tr.innerHTML = `
                <td><strong>${escapeHtml(m.username)}</strong></td>
                <td>${escapeHtml(m.email || "-")}</td>
                <td>${roleCell}</td>
                <td>${actionCell}</td>
            `;

            const roleSel = tr.querySelector(".member-role-sel");
            if (roleSel) {
                roleSel.addEventListener("change", async () => {
                    try {
                        const res = await api(
                            `/api/workspaces/${state.workspaceId}/members/${m.id}/update/`,
                            {
                                method: "POST",
                                body: JSON.stringify({ role: roleSel.value }),
                            }
                        );
                        state.workspaceData.members = res.members;
                        showToast(`Updated ${m.username} to ${roleSel.value}`);
                    } catch (err) {
                        showToast(err.message, true);
                    }
                });
            }

            const remBtn = tr.querySelector(".btn-remove-member");
            if (remBtn) {
                remBtn.addEventListener("click", async () => {
                    try {
                        const res = await api(
                            `/api/workspaces/${state.workspaceId}/members/${m.id}/remove/`,
                            { method: "POST" }
                        );
                        state.workspaceData.members = res.members;
                        renderMembersTable(res.members);
                        showToast(`Removed ${m.username}`);
                    } catch (err) {
                        showToast(err.message, true);
                    }
                });
            }

            tbody.appendChild(tr);
        }
    }

    window.insertSnippet = function (phase, kind) {
        const el =
            phase === "pre"
                ? document.getElementById("preScriptInput")
                : document.getElementById("postScriptInput");
        const snippets = {
            get_base:
                'const baseUrl = pm.environment.get("base_url");\nconsole.log("Using base_url:", baseUrl);\n',
            set_var:
                'pm.environment.set("request_ts", str(int(time.time())));\n',
            add_header:
                'pm.request.headers.add({"key": "X-Client-Time", "value": str(int(time.time()))});\n',
            save_token:
                'const res = pm.response.json();\nconst token = res && (res.token || (res.data && (res.data.token || res.data.access_token)));\nif (token) {\n    pm.environment.set("auth_token", token);\n    console.log("Saved auth_token in workspace env!");\n}\n',
            test_200:
                'pm.test("Status code is 200", lambda: pm.expect(pm.response.code).to.eql(200))\n',
        };
        const text = snippets[kind] || "";
        el.value = (el.value ? el.value.trimEnd() + "\n" : "") + text;
    };

    function openModal(id) {
        document.getElementById(id).classList.remove("hidden");
    }

    function closeModal(id) {
        document.getElementById(id).classList.add("hidden");
    }

    function bindEvents() {
        // Sidebar tabs
        document.querySelectorAll("[data-sidebar-tab]").forEach((btn) => {
            btn.addEventListener("click", () => {
                document
                    .querySelectorAll("[data-sidebar-tab]")
                    .forEach((b) => b.classList.remove("active"));
                document
                    .querySelectorAll(".sidebar-panel")
                    .forEach((p) => p.classList.remove("active"));
                btn.classList.add("active");
                document
                    .getElementById(`sidebar-${btn.dataset.sidebarTab}`)
                    .classList.add("active");
            });
        });

        // Request tabs
        document.querySelectorAll("[data-req-tab]").forEach((btn) => {
            btn.addEventListener("click", () => {
                document
                    .querySelectorAll("[data-req-tab]")
                    .forEach((b) => b.classList.remove("active"));
                document
                    .querySelectorAll(".request-editor .tab-panel")
                    .forEach((p) => p.classList.remove("active"));
                btn.classList.add("active");
                document
                    .getElementById(`req-tab-${btn.dataset.reqTab}`)
                    .classList.add("active");
            });
        });

        // Response tabs
        document.querySelectorAll("[data-resp-tab]").forEach((btn) => {
            btn.addEventListener("click", () => {
                document
                    .querySelectorAll("[data-resp-tab]")
                    .forEach((b) => b.classList.remove("active"));
                document
                    .querySelectorAll(".response-panels .tab-panel")
                    .forEach((p) => p.classList.remove("active"));
                btn.classList.add("active");
                document
                    .getElementById(`resp-tab-${btn.dataset.respTab}`)
                    .classList.add("active");
            });
        });

        // Response mode buttons
        document.querySelectorAll(".resp-mode-btn").forEach((btn) => {
            btn.addEventListener("click", () => {
                document.querySelectorAll("[data-resp-tab]").forEach((b) =>
                    b.classList.toggle("active", b.dataset.respTab === "body")
                );
                document.querySelectorAll(".response-panels .tab-panel").forEach((p) =>
                    p.classList.toggle("active", p.id === "resp-tab-body")
                );
                setResponseViewMode(btn.dataset.respMode);
            });
        });

        // Modal close buttons
        document.querySelectorAll("[data-close-modal]").forEach((btn) => {
            btn.addEventListener("click", () => closeModal(btn.dataset.closeModal));
        });

        document
            .getElementById("workspaceSelect")
            .addEventListener("change", (e) => {
                window.location.href = `/workspaces/${e.target.value}/`;
            });

        document
            .getElementById("btnNewWorkspace")
            .addEventListener("click", () => openModal("modalCreateWorkspace"));

        document
            .getElementById("btnConfirmCreateWorkspace")
            .addEventListener("click", async () => {
                const name = document.getElementById("newWorkspaceName").value.trim();
                const description = document
                    .getElementById("newWorkspaceDesc")
                    .value.trim();
                if (!name) return showToast("Workspace name is required", true);
                try {
                    const res = await api("/api/workspaces/create/", {
                        method: "POST",
                        body: JSON.stringify({ name, description }),
                    });
                    window.location.href = `/workspaces/${res.workspace.id}/`;
                } catch (err) {
                    showToast(err.message, true);
                }
            });

        document
            .getElementById("btnShareWorkspace")
            .addEventListener("click", openShareModal);

        const btnInvite = document.getElementById("btnInviteMember");
        if (btnInvite) {
            btnInvite.addEventListener("click", async () => {
                const identifier = document
                    .getElementById("shareUserInput")
                    .value.trim();
                const role = document.getElementById("shareRoleSelect").value;
                const fb = document.getElementById("shareFeedback");
                fb.classList.add("hidden");
                try {
                    const res = await api(
                        `/api/workspaces/${state.workspaceId}/members/add/`,
                        {
                            method: "POST",
                            body: JSON.stringify({ identifier, role }),
                        }
                    );
                    state.workspaceData.members = res.members;
                    renderMembersTable(res.members);
                    document.getElementById("shareUserInput").value = "";
                    fb.textContent = `Shared workspace with ${identifier} (${role}).`;
                    fb.classList.remove("is-error", "hidden");
                } catch (err) {
                    fb.textContent = err.message;
                    fb.classList.add("is-error");
                    fb.classList.remove("hidden");
                }
            });
        }

        document
            .getElementById("activeEnvSelect")
            .addEventListener("change", (e) => activateEnvironment(e.target.value));

        document
            .getElementById("btnManageEnv")
            .addEventListener("click", () => openEnvModal());

        document
            .getElementById("btnAddEnvVarRow")
            .addEventListener("click", () => appendEnvVarRow());

        document
            .getElementById("btnSaveEnvVars")
            .addEventListener("click", saveEnvModal);

        document
            .getElementById("btnDeleteEnv")
            .addEventListener("click", async () => {
                if (!state.canEdit || !state.editingEnvId) return;
                if (!confirm("Delete this workspace environment?")) return;
                try {
                    await api(
                        `/api/workspaces/${state.workspaceId}/environments/${state.editingEnvId}/delete/`,
                        { method: "POST" }
                    );
                    closeModal("modalEditEnv");
                    await loadWorkspaceState();
                    showToast("Environment deleted");
                } catch (err) {
                    showToast(err.message, true);
                }
            });

        document
            .getElementById("btnCreateEnvSidebar")
            .addEventListener("click", () => openModal("modalCreateEnv"));

        document
            .getElementById("btnConfirmCreateEnv")
            .addEventListener("click", async () => {
                const name = document.getElementById("newEnvName").value.trim();
                const baseUrl = document
                    .getElementById("newEnvBaseUrl")
                    .value.trim();
                if (!name) return showToast("Environment name is required", true);
                try {
                    await api(
                        `/api/workspaces/${state.workspaceId}/environments/create/`,
                        {
                            method: "POST",
                            body: JSON.stringify({ name, base_url: baseUrl }),
                        }
                    );
                    document.getElementById("newEnvName").value = "";
                    closeModal("modalCreateEnv");
                    await loadWorkspaceState();
                    showToast("Environment created");
                } catch (err) {
                    showToast(err.message, true);
                }
            });

        document
            .getElementById("btnNewCollection")
            .addEventListener("click", () => openModal("modalCreateCollection"));

        document
            .getElementById("btnImportCollection")
            .addEventListener("click", () => {
                document.getElementById("importFileInput").value = "";
                document.getElementById("importRawJsonInput").value = "";
                document.getElementById("importFeedback").classList.add("hidden");
                openModal("modalImportCollection");
            });

        document
            .getElementById("btnConfirmImportCollection")
            .addEventListener("click", async () => {
                const fileInput = document.getElementById("importFileInput");
                const rawJson = document.getElementById("importRawJsonInput").value.trim();
                const fb = document.getElementById("importFeedback");
                const btn = document.getElementById("btnConfirmImportCollection");
                fb.classList.add("hidden");

                if (!fileInput.files.length && !rawJson) {
                    fb.textContent = "Please choose a JSON file or paste collection JSON.";
                    fb.classList.add("is-error");
                    fb.classList.remove("hidden");
                    return;
                }

                btn.disabled = true;
                btn.textContent = "Importing...";
                try {
                    let res;
                    if (fileInput.files.length > 0) {
                        const fd = new FormData();
                        fd.append("file", fileInput.files[0]);
                        const rawRes = await fetch(
                            `/api/workspaces/${state.workspaceId}/import/`,
                            {
                                method: "POST",
                                headers: { "X-CSRFToken": BOOT.csrfToken },
                                body: fd,
                            }
                        );
                        res = await rawRes.json().catch(() => ({}));
                        if (!rawRes.ok) {
                            throw new Error(res.error || `Import failed (${rawRes.status})`);
                        }
                    } else {
                        res = await api(`/api/workspaces/${state.workspaceId}/import/`, {
                            method: "POST",
                            body: JSON.stringify({ raw_json: rawJson }),
                        });
                    }

                    closeModal("modalImportCollection");
                    await loadWorkspaceState();
                    showToast(
                        `Imported ${res.collections_created} folders, ${res.requests_created} requests (${res.variables_added} env vars added)`
                    );
                } catch (err) {
                    fb.textContent = err.message;
                    fb.classList.add("is-error");
                    fb.classList.remove("hidden");
                } finally {
                    btn.disabled = false;
                    btn.textContent = "Import into Workspace";
                }
            });

        document
            .getElementById("collectionSearchInput")
            .addEventListener("input", (e) => {
                state.searchQuery = e.target.value;
                renderCollections();
            });

        document
            .getElementById("btnConfirmCreateCollection")
            .addEventListener("click", async () => {
                const name = document.getElementById("newCollectionName").value.trim();
                if (!name) return showToast("Collection name is required", true);
                try {
                    await api(
                        `/api/workspaces/${state.workspaceId}/collections/create/`,
                        {
                            method: "POST",
                            body: JSON.stringify({ name }),
                        }
                    );
                    document.getElementById("newCollectionName").value = "";
                    closeModal("modalCreateCollection");
                    await loadWorkspaceState();
                    showToast("Collection created");
                } catch (err) {
                    showToast(err.message, true);
                }
            });

        document.getElementById("btnNewRequest").addEventListener("click", () => {
            const preferredColId =
                state.currentRequest.collection_id ||
                Array.from(state.expandedFolders)[0] ||
                (state.workspaceData?.collections || [])[0]?.id ||
                null;
            const fresh = defaultRequest();
            fresh.collection_id = preferredColId;
            openRequestTab(fresh, { forceNew: true });
            document.getElementById("reqName").focus();
        });

        document.getElementById("btnNewTabInline").addEventListener("click", () => {
            const fresh = defaultRequest();
            fresh.collection_id = state.currentRequest.collection_id || null;
            openRequestTab(fresh, { forceNew: true });
        });

        document
            .getElementById("btnConfirmExportCollection")
            .addEventListener("click", async () => {
                if (!state.exportingColId) return;
                const fmt = document.getElementById("exportFormatSelect").value;
                const url = `/api/workspaces/${state.workspaceId}/collections/${state.exportingColId}/export/?format=${encodeURIComponent(fmt)}`;
                try {
                    const resp = await fetch(url);
                    if (!resp.ok) {
                        const errData = await resp.json().catch(() => ({}));
                        throw new Error(errData.error || `Export failed (${resp.status})`);
                    }
                    const blob = await resp.blob();
                    const disp = resp.headers.get("Content-Disposition") || "";
                    const m = disp.match(/filename="([^"]+)"/);
                    const filename = m ? m[1] : "collection.json";
                    const a = document.createElement("a");
                    const objUrl = URL.createObjectURL(blob);
                    a.href = objUrl;
                    a.download = filename;
                    document.body.appendChild(a);
                    a.click();
                    a.remove();
                    URL.revokeObjectURL(objUrl);
                    closeModal("modalExportCollection");
                    showToast(`Exported ${filename}`);
                } catch (err) {
                    showToast(err.message, true);
                }
            });

        document.getElementById("btnCodeSnippet").addEventListener("click", () => {
            refreshCodeSnippetModal();
            openModal("modalCodeSnippet");
        });
        document
            .getElementById("codeLangSelect")
            .addEventListener("change", refreshCodeSnippetModal);
        document
            .getElementById("codeResolveEnvChk")
            .addEventListener("change", refreshCodeSnippetModal);
        document
            .getElementById("btnCopyCodeSnippet")
            .addEventListener("click", async () => {
                const text = document.getElementById("codeSnippetOutput").textContent || "";
                try {
                    await navigator.clipboard.writeText(text);
                    showToast("Code copied to clipboard");
                } catch {
                    showToast("Copy failed", true);
                }
            });

        document
            .getElementById("btnSaveRequest")
            .addEventListener("click", saveCurrentRequest);

        document
            .getElementById("btnSendRequest")
            .addEventListener("click", sendCurrentRequest);

        document.getElementById("reqName").addEventListener("input", markActiveTabDirty);
        document.getElementById("reqUrl").addEventListener("input", () => {
            updateUrlPreview();
            markActiveTabDirty();
        });
        document.getElementById("reqMethod").addEventListener("change", () => {
            updateMethodColor();
            markActiveTabDirty();
        });
        ["bodyRawInput", "preScriptInput", "postScriptInput"].forEach((id) => {
            document.getElementById(id).addEventListener("input", markActiveTabDirty);
        });
        document
            .getElementById("authTypeSelect")
            .addEventListener("change", toggleAuthBoxes);

        document.getElementById("btnUseEnvToken").addEventListener("click", () => {
            document.getElementById("bearerTokenInput").value = "{{auth_token}}";
        });

        document.querySelectorAll('input[name="bodyType"]').forEach((r) => {
            r.addEventListener("change", toggleBodyBoxes);
        });

        document.getElementById("btnFormatJsonBody").addEventListener("click", () => {
            const el = document.getElementById("bodyRawInput");
            try {
                // Strip // and /* */ comments outside strings before formatting
                const stripped = el.value.replace(
                    /"(?:\\.|[^"\\])*"|\/\/[^\n]*|\/\*[\s\S]*?\*\//g,
                    (m) => (m.startsWith('"') ? m : "")
                ).replace(/,\s*([}\]])/g, "$1");
                el.value = JSON.stringify(JSON.parse(stripped), null, 2);
            } catch {
                showToast("Body is not valid JSON", true);
            }
        });

        document.getElementById("btnCopyResponse").addEventListener("click", async () => {
            if (!state.lastResponse) return;
            try {
                await navigator.clipboard.writeText(
                    state.lastResponse.pretty_body || state.lastResponse.response_body || ""
                );
                showToast("Response copied");
            } catch {
                showToast("Copy failed", true);
            }
        });

        document
            .getElementById("btnClearHistory")
            .addEventListener("click", async () => {
                if (!state.canEdit) return;
                await api(`/api/workspaces/${state.workspaceId}/history/clear/`, {
                    method: "POST",
                });
                await loadWorkspaceState();
                showToast("History cleared");
            });

        // Execution mode persistence
        const execSelect = document.getElementById("execModeSelect");
        if (execSelect) {
            try {
                const savedMode = localStorage.getItem("agpm_exec_mode");
                if (savedMode && ["auto", "server", "browser"].includes(savedMode)) {
                    execSelect.value = savedMode;
                }
            } catch { }
            execSelect.addEventListener("change", () => {
                try {
                    localStorage.setItem("agpm_exec_mode", execSelect.value);
                } catch { }
                updateUrlPreview();
            });
        }

        // PWA Install button
        const installBtn = document.getElementById("btnInstallPwa");
        if (installBtn) {
            const isStandalone =
                window.matchMedia("(display-mode: standalone)").matches ||
                window.navigator.standalone === true;
            if (isStandalone) {
                installBtn.textContent = "App Mode";
                installBtn.disabled = true;
            }
            installBtn.addEventListener("click", async () => {
                if (window._agpmInstallPrompt) {
                    window._agpmInstallPrompt.prompt();
                    const choice = await window._agpmInstallPrompt.userChoice;
                    if (choice && choice.outcome === "accepted") {
                        showToast("Installing AGPostmaster app...");
                    }
                    window._agpmInstallPrompt = null;
                } else {
                    showToast("Use your browser menu -> 'Install AGPostmaster' / 'Add to Home Screen'.");
                }
            });
        }

        // Subscription modal & purchase actions
        const subBtn = document.getElementById("btnSubscription");
        if (subBtn) {
            subBtn.addEventListener("click", () => openSubscriptionModal());
        }
        const btnBuyDaily = document.getElementById("btnBuyDailyPlan");
        if (btnBuyDaily) {
            btnBuyDaily.addEventListener("click", () => purchaseSubscriptionPlan("daily"));
        }
        const btnBuyMonthly = document.getElementById("btnBuyMonthlyPlan");
        if (btnBuyMonthly) {
            btnBuyMonthly.addEventListener("click", () => purchaseSubscriptionPlan("monthly"));
        }

        // Close open 3-dot collection menus on outside click or Escape
        document.addEventListener("click", () => closeAllCollectionMenus());
        document.addEventListener("keydown", (e) => {
            if (e.key === "Escape") closeAllCollectionMenus();
        });

        // Confirmation popup for owner-only deletes
        const btnConfirmDelete = document.getElementById("btnConfirmDelete");
        if (btnConfirmDelete) {
            btnConfirmDelete.addEventListener("click", async () => {
                if (typeof state._pendingDeleteFn !== "function") return;
                btnConfirmDelete.disabled = true;
                btnConfirmDelete.textContent = "Deleting...";
                try {
                    await state._pendingDeleteFn();
                    closeModal("modalConfirmDelete");
                } catch (err) {
                    showToast(err.message, true);
                } finally {
                    btnConfirmDelete.disabled = false;
                    btnConfirmDelete.textContent = "Delete";
                    state._pendingDeleteFn = null;
                }
            });
        }

        // Persist active tab edits right before page refresh/close
        window.addEventListener("beforeunload", () => {
            syncActiveTabFromEditor();
            saveTabsToStorage();
        });

        // Ctrl+Enter / Cmd+Enter to send
        document.getElementById("reqUrl").addEventListener("keydown", (e) => {
            if (e.key === "Enter") {
                e.preventDefault();
                sendCurrentRequest();
            }
        });
    }

    function closeAllCollectionMenus() {
        document.querySelectorAll(".col-dropdown-menu").forEach((m) => {
            m.classList.add("hidden");
        });
    }

    function openDeleteConfirm({ title, message, onConfirm }) {
        document.getElementById("confirmDeleteTitle").textContent = title || "Confirm Delete";
        document.getElementById("confirmDeleteMessage").textContent = message || "Are you sure?";
        state._pendingDeleteFn = onConfirm;
        openModal("modalConfirmDelete");
    }

    function formatDurationMMSS(totalSec) {
        const s = Math.max(0, Math.floor(totalSec || 0));
        const mins = Math.floor(s / 60);
        const secs = s % 60;
        return `${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
    }

    function updateSubscriptionUi(sub) {
        if (!sub) return;
        state.subscription = sub;
        const pill = document.getElementById("btnSubscription");
        if (pill) {
            pill.classList.remove("sub-free", "sub-warn", "sub-expired", "sub-paid");
            if (sub.is_paid) {
                pill.classList.add("sub-paid");
                pill.textContent =
                    sub.plan_type === "daily"
                        ? "₹5 Day Pass • Until 23:59"
                        : "₹100 Pro • Unlimited";
            } else {
                const rem = sub.remaining_seconds ?? 0;
                if (rem <= 0) {
                    pill.classList.add("sub-expired");
                    pill.textContent = "Free 1Hr Ended • Pay ₹5";
                } else if (rem <= 600) {
                    pill.classList.add("sub-warn");
                    pill.textContent = `Free: ${formatDurationMMSS(rem)} left`;
                } else {
                    pill.classList.add("sub-free");
                    pill.textContent = `Free: ${formatDurationMMSS(rem)}`;
                }
            }
        }

        const banner = document.getElementById("subStatusBanner");
        if (banner) {
            banner.classList.toggle("is-locked", !sub.has_access);
            if (sub.is_paid) {
                const label = sub.plan_type === "daily" ? "Daily Pass (₹5)" : "1 Month Unlimited Plan (₹100)";
                banner.innerHTML = `<strong>Active Plan:</strong> ${escapeHtml(label)} &bull; Valid until <strong>${escapeHtml(sub.plan_expires_display || "-")}</strong>`;
            } else {
                const usedMin = Math.floor((sub.daily_seconds_used || 0) / 60);
                const remStr = formatDurationMMSS(sub.remaining_seconds || 0);
                if (sub.has_access) {
                    banner.innerHTML = `<strong>Free Daily Tier:</strong> ${usedMin} / 60 min used today &bull; <strong>${remStr}</strong> remaining before ₹5/day or ₹100/month upgrade is required.`;
                } else {
                    banner.innerHTML = `<strong>1-Hour Daily Free Limit Reached!</strong> Pay <strong>₹5</strong> for unlimited access today until <strong>23:59:59 IST</strong>, or choose the <strong>₹100 / 1 Month Unlimited Plan</strong>.`;
                }
            }
        }

        const tbody = document.querySelector("#subPaymentsTable tbody");
        if (tbody) {
            tbody.innerHTML = "";
            const rows = sub.payments || [];
            if (rows.length === 0) {
                tbody.innerHTML = `<tr><td colspan="5" class="muted-text">No payments yet.</td></tr>`;
            } else {
                for (const p of rows) {
                    const tr = document.createElement("tr");
                    const label = p.plan_type === "daily" ? "Daily Pass" : "Monthly Plan";
                    tr.innerHTML = `
                        <td>${escapeHtml(label)}</td>
                        <td><strong>&#8377;${escapeHtml(p.amount_inr)}</strong></td>
                        <td>${escapeHtml(String(p.payment_method || "").toUpperCase())}</td>
                        <td><code>${escapeHtml(p.transaction_ref || "-")}</code></td>
                        <td>${escapeHtml(p.valid_until || "-")}</td>
                    `;
                    tbody.appendChild(tr);
                }
            }
        }
    }

    function openSubscriptionModal(noticeMsg = "") {
        if (state.subscription) {
            updateSubscriptionUi(state.subscription);
        }
        const fb = document.getElementById("subFeedback");
        if (fb) {
            if (noticeMsg) {
                fb.textContent = noticeMsg;
                fb.classList.add("is-error");
                fb.classList.remove("hidden");
            } else {
                fb.classList.add("hidden");
            }
        }
        openModal("modalSubscription");
    }

    async function syncSubscriptionHeartbeat() {
        try {
            const res = await api("/api/subscription/heartbeat/", { method: "POST" });
            if (res.subscription) {
                const wasLocked = state.subscription && !state.subscription.has_access;
                updateSubscriptionUi(res.subscription);
                if (!res.subscription.has_access && !wasLocked) {
                    openSubscriptionModal(
                        "Your 1-hour free daily session has ended. Choose ₹5/day or ₹100/month to continue."
                    );
                }
            }
        } catch {
            // Ignore transient network failures
        }
    }

    function startSubscriptionTimers() {
        if (startSubscriptionTimers._started) return;
        startSubscriptionTimers._started = true;

        // 1-second local countdown tick while active & visible
        setInterval(() => {
            if (document.hidden || !state.subscription || state.subscription.is_paid) return;
            if (state.subscription.remaining_seconds > 0) {
                state.subscription.remaining_seconds -= 1;
                state.subscription.daily_seconds_used += 1;
                updateSubscriptionUi(state.subscription);
                if (state.subscription.remaining_seconds === 0) {
                    syncSubscriptionHeartbeat();
                }
            }
        }, 1000);

        // 30-second server heartbeat to persist active usage time
        setInterval(() => {
            if (document.hidden) return;
            if (state.subscription && state.subscription.is_paid) return;
            syncSubscriptionHeartbeat();
        }, 30000);
    }

    function loadRazorpayCheckoutScript() {
        if (window.Razorpay) return Promise.resolve();
        return new Promise((resolve, reject) => {
            const s = document.createElement("script");
            s.src = "https://checkout.razorpay.com/v1/checkout.js";
            s.onload = resolve;
            s.onerror = () => reject(new Error("Failed to load Razorpay Checkout"));
            document.head.appendChild(s);
        });
    }

    async function purchaseSubscriptionPlan(planType) {
        const fb = document.getElementById("subFeedback");
        if (fb) fb.classList.add("hidden");

        try {
            const res = await api("/api/subscription/checkout/", {
                method: "POST",
                body: JSON.stringify({ plan_type: planType }),
            });

            if (res.mode !== "razorpay" || !res.order_id) {
                throw new Error("Payment gateway did not return a valid Razorpay order.");
            }

            await loadRazorpayCheckoutScript();
            const rzp = new window.Razorpay({
                key: res.key_id,
                amount: res.amount_paise,
                currency: res.currency || "INR",
                name: "AGPostMAster",
                description:
                    planType === "daily"
                        ? "Daily Unlimited Pass (Valid until 23:59:59 IST)"
                        : "1 Month Unlimited Plan",
                order_id: res.order_id,
                prefill: {
                    name: BOOT.username || "",
                    email: BOOT.userEmail || "",
                },
                theme: {
                    color: "#7c3aed",
                },
                retry: {
                    enabled: true,
                    max_count: 3,
                },
                handler: async function (response) {
                    try {
                        const verified = await api("/api/subscription/verify/", {
                            method: "POST",
                            body: JSON.stringify({
                                razorpay_order_id: response.razorpay_order_id,
                                razorpay_payment_id: response.razorpay_payment_id,
                                razorpay_signature: response.razorpay_signature,
                            }),
                        });
                        updateSubscriptionUi(verified.subscription);
                        showToast("Payment verified & subscription activated!");
                        closeModal("modalSubscription");
                    } catch (verifyErr) {
                        if (fb) {
                            fb.textContent = verifyErr.message;
                            fb.classList.add("is-error");
                            fb.classList.remove("hidden");
                        }
                        showToast(verifyErr.message, true);
                    }
                },
            });
            rzp.on("payment.failed", function (resp) {
                const errObj = resp?.error || {};
                const parts = [errObj.description || "Payment failed or cancelled."];
                if (errObj.reason) parts.push(`Reason: ${errObj.reason}`);
                if (errObj.step) parts.push(`Step: ${errObj.step}`);
                if (errObj.code) parts.push(`Code: ${errObj.code}`);
                const reason = parts.join(" | ");
                if (fb) {
                    fb.textContent = reason;
                    fb.classList.add("is-error");
                    fb.classList.remove("hidden");
                }
                showToast(errObj.description || "Payment failed", true);
            });
            rzp.open();
        } catch (err) {
            if (fb) {
                fb.textContent = err.message;
                fb.classList.add("is-error");
                fb.classList.remove("hidden");
            }
            showToast(err.message, true);
        }
    }

    function openExportModal(col) {
        state.exportingColId = col.id;
        document.getElementById("exportColName").textContent = col.name;
        openModal("modalExportCollection");
    }

    function refreshCodeSnippetModal() {
        const lang = document.getElementById("codeLangSelect").value;
        const resolveEnv = document.getElementById("codeResolveEnvChk").checked;
        document.getElementById("codeSnippetOutput").textContent = buildCodeSnippet(
            lang,
            resolveEnv
        );
    }

    function sanitizeJsonCommentsJs(raw) {
        return String(raw || "")
            .replace(/"(?:\\.|[^"\\])*"|\/\/[^\n]*|\/\*[\s\S]*?\*\//g, (m) =>
                m.startsWith('"') ? m : ""
            )
            .replace(/,\s*([}\]])/g, "$1");
    }

    function buildNormalizedCodeTarget(resolveEnv) {
        const p = collectEditorPayload();
        const maybe = (s) => (resolveEnv ? interpolateLocal(s) : String(s || ""));

        let url = maybe(p.url).trim() || "https://example.com";
        if (!/^[a-zA-Z][a-zA-Z0-9+.-]*:\/\//.test(url) && !url.startsWith("{{") && !url.startsWith("<<")) {
            url = (url.startsWith("localhost") || url.startsWith("127.0.0.1") ? "http://" : "https://") + url;
        }

        const activeParams = (p.params || []).filter((x) => x.enabled !== false && x.key.trim());
        if (activeParams.length > 0) {
            const qs = activeParams
                .map((x) => `${encodeURIComponent(maybe(x.key.trim()))}=${encodeURIComponent(maybe(x.value))}`)
                .join("&");
            url += (url.includes("?") ? "&" : "?") + qs;
        }

        const headers = {};
        for (const h of p.headers || []) {
            if (h.enabled !== false && h.key.trim()) {
                headers[maybe(h.key.trim())] = maybe(h.value);
            }
        }
        const hasAuth = Object.keys(headers).some((k) => k.toLowerCase() === "authorization");
        if (!hasAuth) {
            if (p.auth_type === "bearer") {
                const tok = maybe((p.auth_config || {}).token || "").trim();
                if (tok) headers["Authorization"] = `Bearer ${tok}`;
            } else if (p.auth_type === "basic") {
                const u = maybe((p.auth_config || {}).username || "");
                const pw = maybe((p.auth_config || {}).password || "");
                try {
                    headers["Authorization"] = `Basic ${btoa(`${u}:${pw}`)}`;
                } catch {
                    headers["Authorization"] = `Basic <base64(${u}:${pw})>`;
                }
            }
        }

        const hasCt = Object.keys(headers).some((k) => k.toLowerCase() === "content-type");
        let bodyStr = "";
        let formFields = [];
        if (p.body_type === "raw") {
            bodyStr = maybe(p.body_raw || "");
            if (p.body_raw_format === "json") {
                bodyStr = sanitizeJsonCommentsJs(bodyStr);
            }
            if (!hasCt) {
                const ctMap = {
                    json: "application/json",
                    html: "text/html",
                    xml: "application/xml",
                    text: "text/plain",
                };
                headers["Content-Type"] = ctMap[p.body_raw_format] || "text/plain";
            }
        } else if (p.body_type === "urlencoded") {
            formFields = (p.body_form || [])
                .filter((x) => x.enabled !== false && x.key.trim())
                .map((x) => [maybe(x.key.trim()), maybe(x.value)]);
            bodyStr = formFields
                .map(([k, v]) => `${encodeURIComponent(k)}=${encodeURIComponent(v)}`)
                .join("&");
            if (!hasCt) headers["Content-Type"] = "application/x-www-form-urlencoded";
        } else if (p.body_type === "formdata") {
            formFields = (p.body_form || [])
                .filter((x) => x.enabled !== false && x.key.trim())
                .map((x) => [maybe(x.key.trim()), maybe(x.value)]);
        }

        return {
            method: (p.method || "GET").toUpperCase(),
            url,
            headers,
            bodyType: p.body_type,
            bodyRawFormat: p.body_raw_format,
            bodyStr,
            formFields,
        };
    }

    function escSingle(s) {
        return String(s).replace(/\\/g, "\\\\").replace(/'/g, "\\'");
    }
    function escDouble(s) {
        return String(s).replace(/\\/g, "\\\\").replace(/"/g, '\\"').replace(/\r/g, "").replace(/\n/g, "\\n");
    }
    function escShell(s) {
        return String(s).replace(/'/g, "'\\''");
    }

    function buildCodeSnippet(lang, resolveEnv) {
        const req = buildNormalizedCodeTarget(resolveEnv);
        const hEntries = Object.entries(req.headers);
        const hasBody = req.bodyType !== "none" && (req.bodyStr || req.formFields.length > 0);

        switch (lang) {
            case "curl": {
                const lines = [`curl --location --request ${req.method} '${escShell(req.url)}'`];
                for (const [k, v] of hEntries) {
                    lines.push(`  --header '${escShell(k)}: ${escShell(v)}'`);
                }
                if (req.bodyType === "formdata") {
                    for (const [k, v] of req.formFields) {
                        lines.push(`  --form '${escShell(k)}="${escShell(v)}"'`);
                    }
                } else if (hasBody) {
                    lines.push(`  --data-raw '${escShell(req.bodyStr)}'`);
                }
                return lines.join(" \\\n");
            }

            case "php_curl": {
                const hdrLines = hEntries.map(([k, v]) => `  "${escDouble(k)}: ${escDouble(v)}"`).join(",\n");
                let postFieldCode = "";
                if (req.bodyType === "formdata") {
                    const arr = req.formFields.map(([k, v]) => `    '${escSingle(k)}' => '${escSingle(v)}'`).join(",\n");
                    postFieldCode = `  CURLOPT_POSTFIELDS => [\n${arr}\n  ],`;
                } else if (hasBody) {
                    postFieldCode = `  CURLOPT_POSTFIELDS => '${escSingle(req.bodyStr)}',`;
                }
                return [
                    "<?php",
                    "$curl = curl_init();",
                    "curl_setopt_array($curl, [",
                    `  CURLOPT_URL => '${escSingle(req.url)}',`,
                    "  CURLOPT_RETURNTRANSFER => true,",
                    `  CURLOPT_CUSTOMREQUEST => '${req.method}',`,
                    postFieldCode,
                    hEntries.length ? `  CURLOPT_HTTPHEADER => [\n${hdrLines}\n  ],` : "",
                    "]);",
                    "$response = curl_exec($curl);",
                    "curl_close($curl);",
                    "echo $response;",
                ]
                    .filter(Boolean)
                    .join("\n");
            }

            case "php_guzzle": {
                const hdrArr = hEntries.map(([k, v]) => `        '${escSingle(k)}' => '${escSingle(v)}'`).join(",\n");
                const opts = [];
                if (hEntries.length) opts.push(`    'headers' => [\n${hdrArr}\n    ]`);
                if (req.bodyType === "formdata") {
                    const mp = req.formFields
                        .map(([k, v]) => `        ['name' => '${escSingle(k)}', 'contents' => '${escSingle(v)}']`)
                        .join(",\n");
                    opts.push(`    'multipart' => [\n${mp}\n    ]`);
                } else if (req.bodyType === "urlencoded") {
                    const fp = req.formFields.map(([k, v]) => `        '${escSingle(k)}' => '${escSingle(v)}'`).join(",\n");
                    opts.push(`    'form_params' => [\n${fp}\n    ]`);
                } else if (hasBody) {
                    opts.push(`    'body' => '${escSingle(req.bodyStr)}'`);
                }
                return [
                    "<?php",
                    "require 'vendor/autoload.php';",
                    "$client = new \\GuzzleHttp\\Client();",
                    `$response = $client->request('${req.method}', '${escSingle(req.url)}'${opts.length ? `, [\n${opts.join(",\n")}\n]` : ""});`,
                    "echo $response->getBody();",
                ].join("\n");
            }

            case "nodejs_fetch":
            case "js_fetch": {
                const prefix = lang === "nodejs_fetch" ? "// Node.js 18+ (built-in fetch)\n" : "";
                const opts = { method: req.method };
                if (hEntries.length) opts.headers = req.headers;
                let setup = "";
                if (req.bodyType === "formdata") {
                    setup =
                        "const formData = new FormData();\n" +
                        req.formFields.map(([k, v]) => `formData.append(${JSON.stringify(k)}, ${JSON.stringify(v)});`).join("\n") +
                        "\n\n";
                    if (opts.headers) {
                        for (const k of Object.keys(opts.headers)) {
                            if (k.toLowerCase() === "content-type") delete opts.headers[k];
                        }
                    }
                }
                const optsStr = JSON.stringify(opts, null, 2);
                const bodySnippet =
                    req.bodyType === "formdata"
                        ? optsStr.replace(/\}$/, ',\n  "body": formData\n}')
                        : hasBody
                        ? optsStr.replace(/\}$/, `,\n  "body": ${JSON.stringify(req.bodyStr)}\n}`)
                        : optsStr;
                return (
                    `${prefix}${setup}` +
                    `const response = await fetch(${JSON.stringify(req.url)}, ${bodySnippet});\n` +
                    `const text = await response.text();\n` +
                    `console.log(response.status, text);`
                );
            }

            case "nodejs_axios": {
                const cfg = {
                    method: req.method.toLowerCase(),
                    url: req.url,
                };
                if (hEntries.length) cfg.headers = req.headers;
                if (req.bodyType === "formdata") {
                    const obj = Object.fromEntries(req.formFields);
                    cfg.data = obj;
                } else if (hasBody) {
                    if (req.bodyType === "raw" && req.bodyRawFormat === "json") {
                        try {
                            cfg.data = JSON.parse(req.bodyStr);
                        } catch {
                            cfg.data = req.bodyStr;
                        }
                    } else {
                        cfg.data = req.bodyStr;
                    }
                }
                return [
                    "const axios = require('axios');",
                    "",
                    `const config = ${JSON.stringify(cfg, null, 2)};`,
                    "",
                    "axios.request(config)",
                    "  .then((res) => console.log(res.status, res.data))",
                    "  .catch((err) => console.error(err.response?.status, err.message));",
                ].join("\n");
            }

            case "python_requests": {
                const lines = ["import requests", ""];
                lines.push(`url = ${JSON.stringify(req.url)}`);
                if (hEntries.length) {
                    lines.push(`headers = ${JSON.stringify(req.headers, null, 2)}`);
                }
                let dataArg = "";
                if (req.bodyType === "formdata") {
                    const pairs = req.formFields.map(([k, v]) => `    (${JSON.stringify(k)}, (None, ${JSON.stringify(v)}))`).join(",\n");
                    lines.push(`files = [\n${pairs}\n]`);
                    dataArg = ", files=files";
                } else if (req.bodyType === "urlencoded") {
                    const obj = Object.fromEntries(req.formFields);
                    lines.push(`payload = ${JSON.stringify(obj, null, 2)}`);
                    dataArg = ", data=payload";
                } else if (hasBody) {
                    lines.push(`payload = ${JSON.stringify(req.bodyStr)}`);
                    dataArg = ", data=payload";
                }
                lines.push(
                    `response = requests.request(${JSON.stringify(req.method)}, url${hEntries.length ? ", headers=headers" : ""}${dataArg})`
                );
                lines.push("print(response.status_code, response.text)");
                return lines.join("\n");
            }

            case "python_http": {
                let parsed;
                try {
                    parsed = new URL(req.url);
                } catch {
                    parsed = { protocol: "https:", host: "example.com", pathname: "/", search: "" };
                }
                const connCls = parsed.protocol === "http:" ? "HTTPConnection" : "HTTPSConnection";
                const path = (parsed.pathname || "/") + (parsed.search || "");
                return [
                    "import http.client",
                    "",
                    `conn = http.client.${connCls}(${JSON.stringify(parsed.host)})`,
                    `headers = ${JSON.stringify(req.headers, null, 2)}`,
                    `payload = ${JSON.stringify(hasBody ? req.bodyStr : "")}`,
                    `conn.request(${JSON.stringify(req.method)}, ${JSON.stringify(path)}, payload, headers)`,
                    "res = conn.getresponse()",
                    "print(res.status, res.read().decode('utf-8'))",
                ].join("\n");
            }

            case "dart_http": {
                const hdrLines = hEntries
                    .map(([k, v]) => `  '${escSingle(k)}': '${escSingle(v)}'`)
                    .join(",\n");
                return [
                    "import 'package:http/http.dart' as http;",
                    "",
                    "Future<void> main() async {",
                    `  final request = http.Request('${req.method}', Uri.parse('${escSingle(req.url)}'));`,
                    hEntries.length ? `  request.headers.addAll({\n${hdrLines}\n  });` : "",
                    req.bodyType === "formdata"
                        ? "  // For multipart/form-data use http.MultipartRequest"
                        : hasBody
                        ? `  request.body = '''${req.bodyStr}''';`
                        : "",
                    "  final response = await request.send();",
                    "  final body = await response.stream.bytesToString();",
                    "  print('${response.statusCode}: $body');",
                    "}",
                ]
                    .filter(Boolean)
                    .join("\n");
            }

            case "go_http": {
                const bodyInit = hasBody
                    ? `payload := strings.NewReader("${escDouble(req.bodyStr)}")`
                    : "var payload io.Reader = nil";
                const imports = hasBody
                    ? `import (\n\t"fmt"\n\t"io"\n\t"net/http"\n\t"strings"\n)`
                    : `import (\n\t"fmt"\n\t"io"\n\t"net/http"\n)`;
                const hdrLines = hEntries
                    .map(([k, v]) => `\treq.Header.Add("${escDouble(k)}", "${escDouble(v)}")`)
                    .join("\n");
                return [
                    "package main",
                    "",
                    imports,
                    "",
                    "func main() {",
                    `\t${bodyInit}`,
                    `\treq, err := http.NewRequest("${req.method}", "${escDouble(req.url)}", payload)`,
                    "\tif err != nil { panic(err) }",
                    hdrLines,
                    "\tres, err := http.DefaultClient.Do(req)",
                    "\tif err != nil { panic(err) }",
                    "\tdefer res.Body.Close()",
                    "\tbody, _ := io.ReadAll(res.Body)",
                    "\tfmt.Println(res.StatusCode, string(body))",
                    "}",
                ]
                    .filter(Boolean)
                    .join("\n");
            }

            case "ruby_http": {
                const methodCls = req.method.charAt(0) + req.method.slice(1).toLowerCase();
                const hdrLines = hEntries
                    .map(([k, v]) => `request["${escDouble(k)}"] = "${escDouble(v)}"`)
                    .join("\n");
                return [
                    "require 'uri'",
                    "require 'net/http'",
                    "",
                    `url = URI("${escDouble(req.url)}")`,
                    "http = Net::HTTP.new(url.host, url.port)",
                    "http.use_ssl = (url.scheme == 'https')",
                    `request = Net::HTTP::${methodCls}.new(url)`,
                    hdrLines,
                    hasBody ? `request.body = "${escDouble(req.bodyStr)}"` : "",
                    "response = http.request(request)",
                    "puts \"#{response.code} #{response.read_body}\"",
                ]
                    .filter(Boolean)
                    .join("\n");
            }

            case "dotnet_httpclient": {
                const methodMap = {
                    GET: "HttpMethod.Get",
                    POST: "HttpMethod.Post",
                    PUT: "HttpMethod.Put",
                    DELETE: "HttpMethod.Delete",
                    PATCH: "HttpMethod.Patch",
                    HEAD: "HttpMethod.Head",
                    OPTIONS: "HttpMethod.Options",
                };
                const ctVal =
                    Object.entries(req.headers).find(([k]) => k.toLowerCase() === "content-type")?.[1] ||
                    "application/json";
                const hdrLines = hEntries
                    .filter(([k]) => k.toLowerCase() !== "content-type")
                    .map(([k, v]) => `request.Headers.TryAddWithoutValidation("${escDouble(k)}", "${escDouble(v)}");`)
                    .join("\n");
                return [
                    "using System;",
                    "using System.Net.Http;",
                    "using System.Text;",
                    "",
                    "var client = new HttpClient();",
                    `var request = new HttpRequestMessage(${methodMap[req.method] || `new HttpMethod("${req.method}")`}, "${escDouble(req.url)}");`,
                    hdrLines,
                    hasBody
                        ? `request.Content = new StringContent("${escDouble(req.bodyStr)}", Encoding.UTF8, "${escDouble(ctVal)}");`
                        : "",
                    "var response = await client.SendAsync(request);",
                    "var body = await response.Content.ReadAsStringAsync();",
                    "Console.WriteLine($\"{(int)response.StatusCode} {body}\");",
                ]
                    .filter(Boolean)
                    .join("\n");
            }

            case "java_httpclient": {
                const hdrLines = hEntries
                    .map(([k, v]) => `    .header("${escDouble(k)}", "${escDouble(v)}")`)
                    .join("\n");
                const bodyExpr = hasBody
                    ? `HttpRequest.BodyPublishers.ofString("${escDouble(req.bodyStr)}")`
                    : "HttpRequest.BodyPublishers.noBody()";
                return [
                    "import java.net.URI;",
                    "import java.net.http.HttpClient;",
                    "import java.net.http.HttpRequest;",
                    "import java.net.http.HttpResponse;",
                    "",
                    "HttpClient client = HttpClient.newHttpClient();",
                    "HttpRequest request = HttpRequest.newBuilder()",
                    `    .uri(URI.create("${escDouble(req.url)}"))`,
                    hdrLines,
                    `    .method("${req.method}", ${bodyExpr})`,
                    "    .build();",
                    "HttpResponse<String> response = client.send(request, HttpResponse.BodyHandlers.ofString());",
                    "System.out.println(response.statusCode() + \" \" + response.body());",
                ]
                    .filter(Boolean)
                    .join("\n");
            }

            default:
                return "// Unsupported language";
        }
    }

    bindEvents();
    loadWorkspaceState().catch((err) => showToast(err.message, true));
})();
