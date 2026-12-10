/* 日期工作台交互：日期切换、卡片增删改、完成与撤销、月历、动效与无障碍 */
(function () {
    "use strict";

    var body = document.body;
    var root = document.getElementById('wb-root') || document.body;
    var CSRF =
        (document.querySelector('meta[name="csrf-token"]') || {}).content || "";

    var state = {
        today: root.dataset.today,
        selected: root.dataset.selected,
        month: root.dataset.month,
        tasks: [],
        counts: { pending: 0, completed: 0, total: 0 },
        seq: 0,
        abort: null,
        inflight: new Set(),
        undo: null,
        undoTimer: null,
        monthCursor: root.dataset.month,
        monthCache: new Map(),
        followToday: root.dataset.selected === root.dataset.today,
        reducedMotion: window.matchMedia("(prefers-reduced-motion: reduce)").matches,
        lastFocus: null,
        pendingDelete: null,
        completedCollapsed: false,
    };

    var el = {};
    [
        "task-area",
        "date-title",
        "prev-week",
        "next-week",
        "week-strip",
        "today-link",
        "month-btn",
        "progress-text",
        "progress-bar",
        "progress-fill",
        "add-btn",
        "status-region",
        "pending-list",
        "pending-empty",
        "pending-count",
        "completed-list",
        "completed-empty",
        "completed-count",
        "completed-toggle",
        "completed-wrap",
        "fab",
        "undo-toast",
        "undo-text",
        "undo-btn",
        "undo-close",
        "task-dialog",
        "task-form",
        "dialog-title",
        "dialog-cancel",
        "dialog-save",
        "f-id",
        "f-version",
        "f-title",
        "f-date",
        "f-time",
        "f-notes",
        "err-title",
        "err-date",
        "err-notes",
        "err-form",
        "discard-bar",
        "discard-keep",
        "discard-drop",
        "month-dialog",
        "month-label",
        "month-grid",
        "month-prev",
        "month-next",
        "month-close",
        "confirm-dialog",
        "confirm-name",
        "confirm-cancel",
        "confirm-ok",
        "card-template",
    ].forEach(function (id) {
        el[id.replace(/-([a-z])/g, function (_m, c) {
            return c.toUpperCase();
        })] = document.getElementById(id);
    });

    // ------------------------------------------------------------ 工具

    function uuid() {
        if (window.crypto && typeof window.crypto.randomUUID === "function") {
            return window.crypto.randomUUID();
        }
        return "xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx".replace(/[xy]/g, function (c) {
            var r = (Math.random() * 16) | 0;
            var v = c === "x" ? r : (r & 0x3) | 0x8;
            return v.toString(16);
        });
    }

    function pad(n) {
        return n < 10 ? "0" + n : String(n);
    }

    function parseISODate(text) {
        if (!/^\d{4}-\d{2}-\d{2}$/.test(text || "")) return null;
        var parts = text.split("-").map(Number);
        var d = new Date(parts[0], parts[1] - 1, parts[2]);
        if (
            d.getFullYear() !== parts[0] ||
            d.getMonth() !== parts[1] - 1 ||
            d.getDate() !== parts[2]
        ) {
            return null;
        }
        return d;
    }

    function toISODate(d) {
        return d.getFullYear() + "-" + pad(d.getMonth() + 1) + "-" + pad(d.getDate());
    }

    function weekdayOf(d) {
        return "日一二三四五六".charAt(d.getDay());
    }

    function labelOf(iso) {
        var d = parseISODate(iso);
        if (!d) return iso;
        var text = d.getMonth() + 1 + "月" + d.getDate() + "日 周" + weekdayOf(d);
        if (iso === state.today) text += "（今天）";
        return text;
    }

    function monthLabel(month) {
        var parts = month.split("-");
        return parts[0] + " 年 " + Number(parts[1]) + " 月";
    }

    function shiftMonth(month, delta) {
        var parts = month.split("-").map(Number);
        var d = new Date(parts[0], parts[1] - 1 + delta, 1);
        return d.getFullYear() + "-" + pad(d.getMonth() + 1);
    }

    function compareTasks(a, b) {
        if (!!a.completed !== !!b.completed) return a.completed ? 1 : -1;
        if (!a.completed) {
            var at = a.scheduled_time;
            var bt = b.scheduled_time;
            if (!!at !== !!bt) return at ? -1 : 1;
            if (at && bt && at !== bt) return at < bt ? -1 : 1;
            return a.id - b.id;
        }
        var ax = a.completed_at ? Date.parse(a.completed_at) : null;
        var bx = b.completed_at ? Date.parse(b.completed_at) : null;
        if ((ax === null) !== (bx === null)) return ax === null ? 1 : -1;
        if (ax !== null && ax !== bx) return bx - ax;
        return b.id - a.id;
    }

    function recount() {
        var pending = 0;
        var completed = 0;
        state.tasks.forEach(function (task) {
            if (task.completed) completed += 1;
            else pending += 1;
        });
        state.counts = { pending: pending, completed: completed, total: pending + completed };
    }

    function taskById(id) {
        for (var i = 0; i < state.tasks.length; i += 1) {
            if (state.tasks[i].id === id) return state.tasks[i];
        }
        return null;
    }

    function replaceTask(task) {
        var index = -1;
        for (var i = 0; i < state.tasks.length; i += 1) {
            if (state.tasks[i].id === task.id) {
                index = i;
                break;
            }
        }
        if (index >= 0) state.tasks[index] = task;
        else state.tasks.push(task);
        state.tasks.sort(compareTasks);
        recount();
    }

    function removeTask(id) {
        state.tasks = state.tasks.filter(function (task) {
            return task.id !== id;
        });
        recount();
    }

    function invalidateMonth(dateIso) {
        if (!dateIso) {
            state.monthCache.clear();
            return;
        }
        state.monthCache.delete(dateIso.slice(0, 7));
    }

    // ------------------------------------------------------------ 网络

    function ApiFailure(message, status, data) {
        this.name = "ApiFailure";
        this.message = message;
        this.status = status || 0;
        this.data = data || {};
        this.code = (data && data.error) || "error";
        this.fields = (data && data.fields) || {};
        this.task = (data && data.task) || null;
    }
    ApiFailure.prototype = Object.create(Error.prototype);

    function api(path, options) {
        options = options || {};
        var headers = { Accept: "application/json" };
        if (options.body !== undefined) headers["Content-Type"] = "application/json";
        if (CSRF) headers["X-CSRF-Token"] = CSRF;
        if (options.headers) {
            Object.keys(options.headers).forEach(function (key) {
                headers[key] = options.headers[key];
            });
        }
        return fetch(path, {
            method: options.method || "GET",
            credentials: "same-origin",
            headers: headers,
            body: options.body !== undefined ? JSON.stringify(options.body) : undefined,
            signal: options.signal,
        }).then(
            function (response) {
                if (response.status === 204) return null;
                return response
                    .json()
                    .catch(function () {
                        return null;
                    })
                    .then(function (data) {
                        if (!response.ok) {
                            var message =
                                (data && data.message) || "请求失败（" + response.status + "）";
                            throw new ApiFailure(message, response.status, data);
                        }
                        return data;
                    });
            },
            function (error) {
                if (error && error.name === "AbortError") throw error;
                throw new ApiFailure("网络异常，请检查连接后重试", 0, {});
            }
        );
    }

    function handleAuthFailure(error) {
        if (error && error.status === 401) {
            showStatus("登录状态已失效，正在跳转登录页…", { error: true });
            window.location.href = "/login";
            return true;
        }
        return false;
    }

    // ------------------------------------------------------------ 渲染

    function setBusy(busy) {
        var area = el.taskArea;
        area.setAttribute("aria-busy", busy ? "true" : "false");
        area.classList.toggle("is-loading", !!busy);
    }

    var statusTimer = null;

    function showStatus(text, options) {
        options = options || {};
        var node = el.statusRegion;
        node.textContent = "";
        node.classList.toggle("is-error", !!options.error);
        if (statusTimer) {
            clearTimeout(statusTimer);
            statusTimer = null;
        }
        if (!text) return;
        node.appendChild(document.createTextNode(text));
        if (options.retry) {
            var retry = document.createElement("button");
            retry.type = "button";
            retry.className = "wb-status__retry";
            retry.textContent = "重试";
            retry.addEventListener("click", options.retry);
            node.appendChild(retry);
        }
        if (options.action) {
            var action = document.createElement("button");
            action.type = "button";
            action.className = "wb-status__retry";
            action.textContent = options.action.label;
            action.addEventListener("click", options.action.onClick);
            node.appendChild(action);
        }
        // 普通提示（“已添加”“已完成”）几秒后自动消失，错误与带操作的提示保留
        var sticky = !!options.error || !!options.retry || !!options.action;
        if (!sticky) {
            statusTimer = setTimeout(function () {
                statusTimer = null;
                el.statusRegion.textContent = "";
                el.statusRegion.classList.remove("is-error");
            }, 4000);
        }
    }

    function clearStatus() {
        showStatus("");
    }

    function announce(text) {
        showStatus(text);
    }

    function updateChrome() {
        el.dateTitle.textContent = labelOf(state.selected);
        el.monthBtn.textContent = monthLabel(state.selected.slice(0, 7));
        state.month = state.selected.slice(0, 7);
        state.monthCursor = state.month;
        el.todayLink.classList.toggle("is-hidden", state.selected === state.today);
        renderWeek(state.selected);
        updateProgress();
    }

    function renderWeek(selectedIso) {
        var base = parseISODate(selectedIso);
        if (!base) return;
        var offset = (base.getDay() + 6) % 7; // 周一为首列
        var monday = new Date(base.getFullYear(), base.getMonth(), base.getDate() - offset);

        var summary = state.monthCache.get(selectedIso.slice(0, 7)) || null;
        var html = "";
        for (var i = 0; i < 7; i += 1) {
            var day = new Date(monday.getFullYear(), monday.getMonth(), monday.getDate() + i);
            var iso = toISODate(day);
            var isSelected = iso === selectedIso;
            var isToday = iso === state.today;
            var hasTasks = false;
            var countLabel = "";
            if (summary && summary.days && summary.days[iso]) {
                var info = summary.days[iso];
                hasTasks = info.pending + info.completed > 0;
                if (hasTasks) {
                    countLabel = "，" + info.pending + " 项待办，" + info.completed + " 项已完成";
                }
            }
            var dayLabel =
                day.getMonth() + 1 + "月" + day.getDate() + "日" +
                (isToday ? "，今天" : "") +
                countLabel;
            html +=
                '<a class="wb-day' +
                (isSelected ? " is-selected" : "") +
                (isToday ? " is-today" : "") +
                (hasTasks ? " has-tasks" : "") +
                '" href="/tasks?date=' +
                iso +
                '" data-date="' +
                iso +
                '" aria-label="' +
                dayLabel +
                '"' +
                (isSelected ? ' aria-current="date"' : "") +
                '><span class="wb-day__wd">' +
                "一二三四五六日".charAt(i) +
                '</span><span class="wb-day__num">' +
                day.getDate() +
                '</span><span class="wb-day__dot" aria-hidden="true"></span>' +
                (isToday ? '<span class="wb-sr">（今天）</span>' : "") +
                "</a>";
        }
        el.weekStrip.innerHTML = html;

        var prev = new Date(monday.getFullYear(), monday.getMonth(), monday.getDate() - 7);
        var next = new Date(monday.getFullYear(), monday.getMonth(), monday.getDate() + 7);
        el.prevWeek.setAttribute("href", "/tasks?date=" + toISODate(prev));
        el.nextWeek.setAttribute("href", "/tasks?date=" + toISODate(next));
    }

    function updateProgress() {
        var counts = state.counts;
        var total = counts.total;
        var done = counts.completed;
        var percent = total ? Math.round((done / total) * 100) : 0;
        var html;
        var text;
        if (total === 0) {
            text = "今天没有任务";
            html = text;
        } else if (counts.pending === 0) {
            text = "本日 " + done + " 项任务已全部完成";
            html = "本日 <strong>" + done + "</strong> 项任务已全部完成";
        } else {
            text = "已完成 " + done + " / " + total + " · 还剩 " + counts.pending + " 项";
            html =
                "已完成 <strong>" + done + "</strong> / " + total +
                " · 还剩 <strong>" + counts.pending + "</strong> 项";
        }
        el.progressText.innerHTML = html;
        el.progressBar.hidden = total === 0;
        el.progressBar.setAttribute("aria-valuenow", String(percent));
        el.progressBar.setAttribute("aria-valuetext", text);
        el.progressFill.style.width = percent + "%";
        el.pendingCount.textContent = String(counts.pending);
        el.completedCount.textContent = String(counts.completed);
    }

    function buildCard(task) {
        var fragment = el.cardTemplate.content.cloneNode(true);
        var card = fragment.querySelector(".wb-card");
        card.dataset.id = String(task.id);
        card.dataset.date = task.date;
        card.classList.toggle("is-completed", !!task.completed);

        var check = card.querySelector(".wb-check");
        check.setAttribute("aria-checked", task.completed ? "true" : "false");
        check.setAttribute(
            "aria-label",
            (task.completed ? "恢复任务：" : "完成任务：") + task.title
        );
        if (state.inflight.has(task.id)) check.setAttribute("aria-busy", "true");

        var bodyBtn = card.querySelector(".wb-card__body");
        bodyBtn.setAttribute("aria-label", "编辑任务：" + task.title);

        var titleNode = card.querySelector(".wb-card__title");
        titleNode.textContent = task.title;

        var timeNode = card.querySelector(".wb-card__time");
        if (task.scheduled_time) {
            timeNode.textContent = task.scheduled_time;
            timeNode.hidden = false;
        }

        if (task.notes) {
            var notesNode = card.querySelector(".wb-card__notes");
            notesNode.textContent = task.notes;
            notesNode.hidden = false;
        }

        if (task.legacy_text && (task.legacy_text !== task.title || task.title.length > 60)) {
            var toggle = card.querySelector(".wb-card__original");
            var textNode = card.querySelector(".wb-card__original-text");
            textNode.textContent = task.legacy_text;
            toggle.hidden = false;
            bodyBtn.setAttribute("aria-expanded", "false");
            toggle.addEventListener("click", function () {
                var open = textNode.hidden;
                textNode.hidden = !open;
                toggle.textContent = open ? "收起原文" : "查看原文";
                bodyBtn.setAttribute("aria-expanded", String(open));
            });
        }

        check.addEventListener("click", function (event) {
            event.stopPropagation();
            toggleCompletion(task.id);
        });
        bodyBtn.addEventListener("click", function () {
            var current = taskById(task.id);
            if (current) openEditor("edit", current);
        });

        var menu = card.querySelector(".wb-card__menu");
        var popover = card.querySelector(".wb-card__popover");
        menu.addEventListener("click", function (event) {
            event.stopPropagation();
            closePopovers(popover);
            var open = popover.hidden;
            popover.hidden = !open;
            menu.setAttribute("aria-expanded", String(open));
            card.classList.toggle("is-menu-open", open);
            if (open) {
                fitPopover(popover);
                var first = popover.querySelector("button");
                if (first) first.focus();
            }
        });
        popover.querySelector('[data-action="edit"]').addEventListener("click", function () {
            hidePopover(popover, menu);
            var current = taskById(task.id);
            if (current) openEditor("edit", current);
        });
        popover.querySelector('[data-action="delete"]').addEventListener("click", function () {
            hidePopover(popover, menu);
            askDelete(task.id);
        });

        return card;
    }

    function fitPopover(popover) {
        popover.classList.remove("is-up");
        var rect = popover.getBoundingClientRect();
        if (rect.bottom > window.innerHeight - 8) {
            popover.classList.add("is-up");
        }
    }

    function hidePopover(popover, menu) {
        popover.hidden = true;
        popover.classList.remove("is-up");
        if (menu) menu.setAttribute("aria-expanded", "false");
        var card = popover.closest(".wb-card");
        if (card) card.classList.remove("is-menu-open");
    }

    function closePopovers(except) {
        document.querySelectorAll(".wb-card__popover").forEach(function (node) {
            if (node !== except) {
                node.hidden = true;
                node.classList.remove("is-up");
                var menu = node.parentElement.querySelector(".wb-card__menu");
                if (menu) menu.setAttribute("aria-expanded", "false");
                var card = node.closest(".wb-card");
                if (card) card.classList.remove("is-menu-open");
            }
        });
    }

    function withFlip(mutate) {
        if (state.reducedMotion) {
            mutate();
            return;
        }
        var positions = new Map();
        document.querySelectorAll(".wb-card").forEach(function (card) {
            positions.set(card.dataset.id, card.getBoundingClientRect());
        });
        mutate();
        document.querySelectorAll(".wb-card").forEach(function (card) {
            var previous = positions.get(card.dataset.id);
            if (!previous) return;
            var current = card.getBoundingClientRect();
            var dx = previous.left - current.left;
            var dy = previous.top - current.top;
            if (!dx && !dy) return;
            card.style.transform = "translate(" + dx + "px, " + dy + "px)";
            card.classList.add("is-moving");
            requestAnimationFrame(function () {
                card.style.transform = "";
            });
            card.addEventListener(
                "transitionend",
                function () {
                    card.classList.remove("is-moving");
                },
                { once: true }
            );
        });
    }

    function updateFab() {
        if (!el.fab) return;
        // 内容没有超出一屏时隐藏，避免浮动按钮压住最后一张卡片
        var needsFab = el.taskArea.getBoundingClientRect().bottom > window.innerHeight + 8;
        el.fab.classList.toggle("is-visible", needsFab);
    }

    function render(options) {
        options = options || {};
        var animate = options.animate !== false;
        var pendingHost = el.pendingList;
        var completedHost = el.completedList;

        var pending = state.tasks.filter(function (t) {
            return !t.completed;
        });
        var completed = state.tasks.filter(function (t) {
            return t.completed;
        });

        var paint = function () {
            pendingHost.textContent = "";
            completedHost.textContent = "";
            pending.forEach(function (task) {
                pendingHost.appendChild(buildCard(task));
            });
            completed.forEach(function (task) {
                completedHost.appendChild(buildCard(task));
            });
            el.pendingEmpty.hidden = pending.length > 0;
            el.completedEmpty.hidden = completed.length > 0;
            el.completedWrap.hidden = state.completedCollapsed;
            el.completedToggle.setAttribute(
                "aria-expanded",
                state.completedCollapsed ? "false" : "true"
            );
            updateProgress();
        };

        if (animate) withFlip(paint);
        else paint();

        var panel = el.taskArea;
        if (animate && !state.reducedMotion) {
            panel.classList.remove("is-switching");
            // 触发重排以重启动画
            void panel.offsetWidth;
            panel.classList.add("is-switching");
        }
        updateFab();
    }

    // ------------------------------------------------------------ 数据加载

    function applyDay(data) {
        state.today = data.today;
        state.selected = data.date;
        state.month = data.date.slice(0, 7);
        state.monthCursor = state.month;
        state.tasks = data.tasks.slice().sort(compareTasks);
        state.counts = data.counts;
        state.followToday = data.date === data.today;
        root.dataset.today = data.today;
        root.dataset.selected = data.date;
        root.dataset.month = data.month || state.month;
    }

    function loadDay(date, options) {
        options = options || {};
        var seq = (state.seq += 1);
        if (state.abort) state.abort.abort();
        var controller = new AbortController();
        state.abort = controller;
        setBusy(true);
        return api("/api/tasks?date=" + encodeURIComponent(date), {
            signal: controller.signal,
        }).then(
            function (data) {
                if (seq !== state.seq) return false;
                applyDay(data);
                updateChrome();
                render({ animate: options.animate !== false });
                setBusy(false);
                clearStatus();
                return true;
            },
            function (error) {
                if (error && error.name === "AbortError") return false;
                if (seq !== state.seq) return false;
                setBusy(false);
                if (handleAuthFailure(error)) return false;
                showStatus("加载失败：" + (error.message || "请稍后重试"), {
                    error: true,
                    retry: function () {
                        go(date, { history: "none", animate: false });
                    },
                });
                return false;
            }
        );
    }

    function go(date, options) {
        options = options || {};
        if (!parseISODate(date)) return Promise.resolve(false);
        if (date === state.selected && options.history !== "none") {
            // 同一天：只刷新，不新增历史记录
            return loadDay(date, options).then(function (ok) {
                if (ok) ensureMonth(state.month, true).catch(function () {});
                return ok;
            });
        }
        return loadDay(date, options).then(function (ok) {
            if (!ok) return false;
            if (options.history === "replace") {
                history.replaceState({ date: date }, "", "/tasks?date=" + date);
            } else if (options.history !== "none") {
                history.pushState({ date: date }, "", "/tasks?date=" + date);
            }
            ensureMonth(state.month, true)
                .then(function (summary) {
                    applyWeekDots(summary);
                })
                .catch(function () {});
            return true;
        });
    }

    function ensureMonth(month, force) {
        if (!force && state.monthCache.has(month)) {
            return Promise.resolve(state.monthCache.get(month));
        }
        return api("/api/tasks/summary?month=" + encodeURIComponent(month)).then(function (data) {
            state.monthCache.set(month, data);
            return data;
        });
    }

    function applyWeekDots(summary) {
        if (!summary || !summary.days) return;
        el.weekStrip.querySelectorAll(".wb-day").forEach(function (node) {
            var info = summary.days[node.dataset.date];
            var has = !!info && info.pending + info.completed > 0;
            node.classList.toggle("has-tasks", has);
        });
    }

    // ------------------------------------------------------------ 完成与撤销

    function toggleCompletion(taskId) {
        var task = taskById(taskId);
        if (!task || state.inflight.has(taskId)) return;
        var target = !task.completed;
        var snapshot = {
            completed: task.completed,
            completed_at: task.completed_at,
            version: task.version,
        };

        state.inflight.add(taskId);
        task.completed = target;
        task.completed_at = target ? new Date().toISOString() : null;
        task.version = snapshot.version;
        withFlip(function () {
            state.tasks.sort(compareTasks);
            recount();
            render({ animate: false });
        });
        announce(target ? "已完成：" + task.title : "已恢复为待办：" + task.title);

        api("/api/tasks/" + taskId + "/completion", {
            method: "PUT",
            body: { version: snapshot.version, completed: target },
        })
            .then(function (data) {
                replaceTask(data.task);
                invalidateMonth(data.task.date);
                render({ animate: false });
                if (data.task.completed) showUndo(data.task);
                else hideUndo();
                ensureMonth(state.month, true)
                    .then(applyWeekDots)
                    .catch(function () {});
            })
            .catch(function (error) {
                if (handleAuthFailure(error)) return;
                if (error.status === 409 && error.task) {
                    replaceTask(error.task);
                    render({ animate: false });
                    showStatus("任务已在其他标签页更新，已同步为最新状态", { error: true });
                    return;
                }
                var current = taskById(taskId);
                if (current) {
                    current.completed = snapshot.completed;
                    current.completed_at = snapshot.completed_at;
                    current.version = snapshot.version;
                    withFlip(function () {
                        render({ animate: false });
                    });
                }
                showStatus(
                    (target ? "完成失败：" : "恢复失败：") +
                        (error.message || "请稍后重试") +
                        "，已恢复原状态",
                    {
                        error: true,
                        retry: function () {
                            toggleCompletion(taskId);
                        },
                    }
                );
            })
            .then(function () {
                state.inflight.delete(taskId);
                var card = document.querySelector('.wb-card[data-id="' + taskId + '"] .wb-check');
                if (card) card.removeAttribute("aria-busy");
            });
    }

    function showUndo(task) {
        clearTimeout(state.undoTimer);
        state.undo = { id: task.id, date: task.date, title: task.title };
        el.undoText.textContent = "已完成：" + task.title;
        el.undoToast.hidden = false;
        state.undoTimer = setTimeout(hideUndo, 5000);
    }

    function hideUndo() {
        clearTimeout(state.undoTimer);
        state.undoTimer = null;
        state.undo = null;
        el.undoToast.hidden = true;
    }

    function undoCompletion() {
        var pending = state.undo;
        hideUndo();
        if (!pending) return;
        var current = taskById(pending.id);
        var version = current ? current.version : null;
        if (version === null) {
            // 任务已不在当前视图（切换过日期），先查询该日数据再撤销
            api("/api/tasks?date=" + pending.date)
                .then(function (data) {
                    var match = (data.tasks || []).filter(function (t) {
                        return t.id === pending.id;
                    })[0];
                    if (!match) {
                        showStatus("任务已删除，无法撤销", { error: true });
                        return null;
                    }
                    return api("/api/tasks/" + pending.id + "/completion", {
                        method: "PUT",
                        body: { version: match.version, completed: false },
                    });
                })
                .then(function (data) {
                    if (!data) return;
                    afterUndo(data.task);
                })
                .catch(function (error) {
                    if (handleAuthFailure(error)) return;
                    showStatus("撤销失败：" + (error.message || "请稍后重试"), { error: true });
                });
            return;
        }
        api("/api/tasks/" + pending.id + "/completion", {
            method: "PUT",
            body: { version: version, completed: false },
        })
            .then(function (data) {
                afterUndo(data.task);
            })
            .catch(function (error) {
                if (handleAuthFailure(error)) return;
                showStatus("撤销失败：" + (error.message || "请稍后重试"), { error: true });
            });
    }

    function afterUndo(task) {
        if (task && task.date === state.selected) {
            replaceTask(task);
            withFlip(function () {
                render({ animate: false });
            });
        }
        invalidateMonth(task ? task.date : state.selected);
        ensureMonth(state.month, true)
            .then(applyWeekDots)
            .catch(function () {});
        announce("已撤销完成：" + (task ? task.title : ""));
        showUndoNone();
    }

    function showUndoNone() {
        el.undoToast.hidden = true;
    }

    // ------------------------------------------------------------ 编辑弹层

    var editor = {
        mode: "create",
        taskId: null,
        requestId: null,
        snapshot: null,
        saving: false,
    };

    function readForm() {
        return {
            title: el.fTitle.value,
            date: el.fDate.value,
            scheduled_time: el.fTime.value || "",
            notes: el.fNotes.value,
        };
    }

    function formSnapshot() {
        var form = readForm();
        return [form.title, form.date, form.scheduled_time, form.notes].join("\u0001");
    }

    function clearFieldErrors() {
        ["errTitle", "errDate", "errNotes", "errForm"].forEach(function (key) {
            el[key].hidden = true;
            el[key].textContent = "";
        });
        [el.fTitle, el.fDate, el.fNotes].forEach(function (input) {
            input.removeAttribute("aria-invalid");
            input.removeAttribute("aria-describedby");
        });
    }

    function showFieldErrors(fields) {
        var map = {
            title: [el.errTitle, el.fTitle],
            date: [el.errDate, el.fDate],
            notes: [el.errNotes, el.fNotes],
            scheduled_time: [el.errDate, el.fTime],
        };
        var first = null;
        Object.keys(fields).forEach(function (key) {
            var pair = map[key];
            if (!pair) return;
            pair[0].textContent = fields[key];
            pair[0].hidden = false;
            pair[1].setAttribute("aria-invalid", "true");
            if (!first) first = pair[1];
        });
        if (fields.body || fields.request_id) {
            el.errForm.textContent = fields.body || fields.request_id;
            el.errForm.hidden = false;
        }
        if (first) first.focus();
    }

    function openEditor(mode, task) {
        clearFieldErrors();
        el.discardBar.hidden = true;
        editor.mode = mode;
        editor.taskId = task ? task.id : null;
        el.fId.value = task ? String(task.id) : "";
        el.fVersion.value = task ? String(task.version) : "";
        el.fTitle.value = task ? task.title : "";
        el.fDate.value = task ? task.date : state.selected;
        el.fTime.value = task && task.scheduled_time ? task.scheduled_time : "";
        el.fNotes.value = task && task.notes ? task.notes : "";
        if (task && task.is_legacy && task.legacy_text) {
            el.fTitle.value = task.legacy_text.slice(0, 120);
        }
        el.dialogTitle.textContent = task ? "编辑任务" : "新增任务";
        el.dialogSave.textContent = "保存";
        editor.requestId = uuid();
        editor.snapshot = formSnapshot();
        state.lastFocus = document.activeElement;
        el.taskDialog.showModal();
        requestAnimationFrame(function () {
            el.fTitle.focus();
            el.fTitle.select();
        });
    }

    function isDirty() {
        return editor.snapshot !== null && formSnapshot() !== editor.snapshot;
    }

    function requestCloseEditor() {
        if (editor.saving) return;
        if (!isDirty()) {
            closeEditor();
            return;
        }
        el.discardBar.hidden = false;
        el.discardKeep.focus();
    }

    function closeEditor() {
        if (el.taskDialog.open) el.taskDialog.close();
        editor.snapshot = null;
        editor.taskId = null;
        if (state.lastFocus && document.contains(state.lastFocus)) {
            state.lastFocus.focus();
        }
    }

    function validateForm(form) {
        var errors = {};
        var title = form.title.trim();
        if (!title) errors.title = "标题不能为空";
        else if (title.length > 120) errors.title = "标题最多 120 个字";
        if (!parseISODate(form.date)) errors.date = "请选择有效日期";
        if (form.notes.trim().length > 2000) errors.notes = "备注最多 2000 个字";
        return errors;
    }

    function saveTask(event) {
        event.preventDefault();
        if (editor.saving) return;
        var form = readForm();
        var errors = validateForm(form);
        clearFieldErrors();
        if (Object.keys(errors).length) {
            showFieldErrors(errors);
            return;
        }
        editor.saving = true;
        el.dialogSave.disabled = true;
        el.dialogSave.textContent = "保存中…";

        var payload = {
            title: form.title.trim(),
            date: form.date,
            scheduled_time: form.scheduled_time || null,
            notes: form.notes.trim() ? form.notes.trim() : null,
        };

        var request;
        if (editor.mode === "create") {
            payload.request_id = editor.requestId;
            request = api("/api/tasks", { method: "POST", body: payload });
        } else {
            payload.version = Number(el.fVersion.value);
            request = api("/api/tasks/" + editor.taskId, { method: "PATCH", body: payload });
        }

        request
            .then(function (data) {
                var task = data.task;
                editor.snapshot = null;
                closeEditor();
                invalidateMonth(task.date);
                if (task.date === state.selected) {
                    replaceTask(task);
                    render({ animate: false });
                    announce(editor.mode === "create" ? "已添加：" + task.title : "已保存修改");
                } else {
                    showStatus("已保存到 " + labelOf(task.date), {
                        action: {
                            label: "查看该日",
                            onClick: function () {
                                go(task.date, { history: "push" });
                            },
                        },
                    });
                }
                ensureMonth(state.month, true)
                    .then(applyWeekDots)
                    .catch(function () {});
            })
            .catch(function (error) {
                if (handleAuthFailure(error)) return;
                if (error.status === 409 && error.task) {
                    el.errForm.textContent = "任务已被其他标签页修改，请刷新后重试";
                    el.errForm.hidden = false;
                    state.tasks = state.tasks.map(function (t) {
                        return t.id === error.task.id ? error.task : t;
                    });
                    render({ animate: false });
                    return;
                }
                if (error.status === 422) {
                    showFieldErrors(error.fields || {});
                    return;
                }
                el.errForm.textContent = error.message || "保存失败，请稍后重试";
                el.errForm.hidden = false;
            })
            .then(function () {
                editor.saving = false;
                el.dialogSave.disabled = false;
                el.dialogSave.textContent = "保存";
            });
    }

    // ------------------------------------------------------------ 删除

    function askDelete(taskId) {
        var task = taskById(taskId);
        if (!task) return;
        state.pendingDelete = task;
        el.confirmName.textContent = task.title;
        state.lastFocus = document.activeElement;
        el.confirmDialog.showModal();
        requestAnimationFrame(function () {
            el.confirmCancel.focus();
        });
    }

    function confirmDelete() {
        var task = state.pendingDelete;
        if (!task) return;
        el.confirmOk.disabled = true;
        api("/api/tasks/" + task.id, {
            method: "DELETE",
            headers: { "If-Match": String(task.version) },
        })
            .then(function () {
                removeTask(task.id);
                el.confirmDialog.close();
                state.pendingDelete = null;
                render({ animate: false });
                invalidateMonth(task.date);
                ensureMonth(state.month, true)
                    .then(applyWeekDots)
                    .catch(function () {});
                announce("已删除：" + task.title);
            })
            .catch(function (error) {
                if (handleAuthFailure(error)) return;
                el.confirmDialog.close();
                showStatus("删除失败：" + (error.message || "请稍后重试"), {
                    error: true,
                    retry: function () {
                        askDelete(task.id);
                    },
                });
            })
            .then(function () {
                el.confirmOk.disabled = false;
            });
    }

    // ------------------------------------------------------------ 月历

    function openMonth() {
        state.monthCursor = state.selected.slice(0, 7);
        state.lastFocus = document.activeElement;
        el.monthBtn.setAttribute("aria-expanded", "true");
        el.monthDialog.showModal();
        renderMonth();
    }

    function closeMonth() {
        el.monthBtn.setAttribute("aria-expanded", "false");
        if (el.monthDialog.open) el.monthDialog.close();
        if (state.lastFocus && document.contains(state.lastFocus)) {
            state.lastFocus.focus();
        }
    }

    function renderMonth() {
        var month = state.monthCursor;
        el.monthLabel.textContent = monthLabel(month);
        el.monthGrid.setAttribute("aria-busy", "true");
        ensureMonth(month)
            .then(function (summary) {
                var parts = month.split("-").map(Number);
                var first = new Date(parts[0], parts[1] - 1, 1);
                var daysInMonth = new Date(parts[0], parts[1], 0).getDate();
                var lead = (first.getDay() + 6) % 7;
                var html = "";
                for (var i = 0; i < lead; i += 1) {
                    html += '<span class="wb-month__day is-blank" aria-hidden="true"></span>';
                }
                for (var day = 1; day <= daysInMonth; day += 1) {
                    var iso = month + "-" + pad(day);
                    var info = (summary.days && summary.days[iso]) || { pending: 0, completed: 0 };
                    var total = info.pending + info.completed;
                    var classes = "wb-month__day";
                    if (iso === state.selected) classes += " is-selected";
                    if (iso === state.today) classes += " is-today";
                    var label = parts[1] + "月" + day + "日";
                    if (iso === state.today) label += "，今天";
                    if (total > 0) {
                        label += "，" + info.pending + " 项待办，" + info.completed + " 项已完成";
                    } else {
                        label += "，没有任务";
                    }
                    var badge = "";
                    if (total > 0) {
                        var count = info.pending > 0 ? info.pending : info.completed;
                        var doneOnly = info.pending === 0;
                        badge =
                            '<span class="wb-month__badge' +
                            (doneOnly ? " is-done-only" : "") +
                            '" aria-hidden="true">' +
                            count +
                            "</span>";
                    }
                    html +=
                        '<button type="button" class="' +
                        classes +
                        '" data-date="' +
                        iso +
                        '" aria-label="' +
                        label +
                        '"' +
                        (iso === state.selected ? ' aria-current="date"' : "") +
                        "><span>" +
                        day +
                        "</span>" +
                        badge +
                        "</button>";
                }
                el.monthGrid.innerHTML = html;
                el.monthGrid.setAttribute("aria-busy", "false");
                el.monthGrid.querySelectorAll(".wb-month__day[data-date]").forEach(function (node) {
                    node.addEventListener("click", function () {
                        closeMonth();
                        go(node.dataset.date, { history: "push" });
                    });
                });
            })
            .catch(function (error) {
                el.monthGrid.setAttribute("aria-busy", "false");
                if (handleAuthFailure(error)) return;
                el.monthLabel.textContent = monthLabel(month) + "（加载失败）";
            });
    }

    // ------------------------------------------------------------ 跨午夜

    function serverToday() {
        try {
            return new Intl.DateTimeFormat("en-CA", {
                timeZone: "Asia/Shanghai",
                year: "numeric",
                month: "2-digit",
                day: "2-digit",
            }).format(new Date());
        } catch (error) {
            return null;
        }
    }

    function checkMidnight() {
        var today = serverToday();
        if (!today || today === state.today) return;
        var following = state.selected === state.today;
        state.today = today;
        root.dataset.today = today;
        if (following && state.followToday) {
            go(today, { history: "replace" });
        } else {
            renderWeek(state.selected);
            el.todayLink.classList.remove("is-hidden");
        }
    }

    // ------------------------------------------------------------ 事件绑定

    function bind() {
        el.addBtn.addEventListener("click", function () {
            openEditor("create", null);
        });
        el.fab.addEventListener("click", function () {
            openEditor("create", null);
        });

        el.weekStrip.addEventListener("click", function (event) {
            var link = event.target.closest(".wb-day");
            if (!link) return;
            event.preventDefault();
            go(link.dataset.date, { history: "push" });
        });

        el.weekStrip.addEventListener("keydown", function (event) {
            if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
            var days = Array.prototype.slice.call(el.weekStrip.querySelectorAll(".wb-day"));
            var index = days.indexOf(document.activeElement);
            if (index < 0) return;
            var next = days[index + (event.key === "ArrowRight" ? 1 : -1)];
            if (next) {
                event.preventDefault();
                next.focus();
            }
        });

        el.prevWeek.addEventListener("click", function (event) {
            event.preventDefault();
            go(el.prevWeek.dataset.week, { history: "push" });
        });
        el.nextWeek.addEventListener("click", function (event) {
            event.preventDefault();
            go(el.nextWeek.dataset.week, { history: "push" });
        });
        el.todayLink.addEventListener("click", function (event) {
            event.preventDefault();
            go(state.today, { history: "push" });
        });

        el.monthBtn.addEventListener("click", openMonth);
        el.monthClose.addEventListener("click", closeMonth);
        el.monthPrev.addEventListener("click", function () {
            state.monthCursor = shiftMonth(state.monthCursor, -1);
            renderMonth();
        });
        el.monthNext.addEventListener("click", function () {
            state.monthCursor = shiftMonth(state.monthCursor, 1);
            renderMonth();
        });

        el.completedToggle.addEventListener("click", function () {
            state.completedCollapsed = !state.completedCollapsed;
            el.completedWrap.hidden = state.completedCollapsed;
            el.completedToggle.setAttribute(
                "aria-expanded",
                state.completedCollapsed ? "false" : "true"
            );
        });

        el.taskForm.addEventListener("submit", saveTask);
        el.fTitle.addEventListener("input", function () {
            el.errTitle.hidden = true;
            el.fTitle.removeAttribute("aria-invalid");
        });
        el.fNotes.addEventListener("input", function () {
            el.errNotes.hidden = true;
        });
        el.dialogCancel.addEventListener("click", requestCloseEditor);
        el.taskDialog.addEventListener("cancel", function (event) {
            event.preventDefault();
            requestCloseEditor();
        });
        el.discardKeep.addEventListener("click", function () {
            el.discardBar.hidden = true;
            el.fTitle.focus();
        });
        el.discardDrop.addEventListener("click", function () {
            el.discardBar.hidden = true;
            closeEditor();
        });

        el.confirmCancel.addEventListener("click", function () {
            state.pendingDelete = null;
            el.confirmDialog.close();
            if (state.lastFocus && document.contains(state.lastFocus)) {
                state.lastFocus.focus();
            }
        });
        el.confirmOk.addEventListener("click", confirmDelete);
        el.confirmDialog.addEventListener("cancel", function (event) {
            event.preventDefault();
            state.pendingDelete = null;
            el.confirmDialog.close();
        });

        el.undoBtn.addEventListener("click", undoCompletion);
        el.undoClose.addEventListener("click", hideUndo);

        document.addEventListener("click", function (event) {
            if (!event.target.closest(".wb-card__menu") && !event.target.closest(".wb-card__popover")) {
                closePopovers(null);
            }
        });
        document.addEventListener("keydown", function (event) {
            if (event.key === "Escape") closePopovers(null);
        });

        window.addEventListener("popstate", function () {
            var params = new URLSearchParams(window.location.search);
            var date = params.get("date");
            if (date && parseISODate(date)) loadDay(date, { animate: true });
        });

        window.addEventListener("focus", checkMidnight);
        window.addEventListener("resize", function () {
            updateFab();
            closePopovers(null);
        });
        // 页面或列表滚动时收起菜单，避免菜单停留在旧位置
        window.addEventListener(
            "scroll",
            function () {
                closePopovers(null);
            },
            { passive: true, capture: true }
        );
        setInterval(checkMidnight, 30000);
    }

    // ------------------------------------------------------------ 启动

    function bootstrap() {
        bind();
        render({ animate: false });
        setBusy(true);
        loadDay(state.selected, { animate: false })
            .then(function (ok) {
                if (!ok) return null;
                return ensureMonth(state.month, true);
            })
            .then(function (summary) {
                if (summary) applyWeekDots(summary);
                updateChrome();
            })
            .catch(function () {});
    }

    if (document.readyState === "loading") {
        document.addEventListener("DOMContentLoaded", bootstrap);
    } else {
        bootstrap();
    }
})();
