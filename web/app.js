"use strict";

(function initTodoApp() {
  const state = {
    tasks: [],
    stats: { total: 0, completed: 0, incomplete: 0 },
    filter: "all",
    busy: false,
  };

  const els = {
    healthBadge: document.getElementById("health-badge"),
    healthLabel: document.getElementById("health-label"),
    refreshBtn: document.getElementById("refresh-btn"),
    statTotal: document.getElementById("stat-total"),
    statCompleted: document.getElementById("stat-completed"),
    statIncomplete: document.getElementById("stat-incomplete"),
    progressFill: document.getElementById("progress-fill"),
    progressCaption: document.getElementById("progress-caption"),
    form: document.getElementById("todo-form"),
    input: document.getElementById("todo-input"),
    addBtn: document.getElementById("add-btn"),
    feedbackBanner: document.getElementById("feedback-banner"),
    feedbackText: document.getElementById("feedback-text"),
    feedbackClose: document.getElementById("feedback-close"),
    filterButtons: Array.from(document.querySelectorAll(".filter-btn")),
    todoList: document.getElementById("todo-list"),
    emptyState: document.getElementById("empty-state"),
    emptyTitle: document.getElementById("empty-title"),
    emptyDesc: document.getElementById("empty-desc"),
  };

  function showFeedback(message, tone) {
    els.feedbackText.textContent = message;
    els.feedbackBanner.dataset.tone = tone || "error";
    els.feedbackBanner.hidden = false;
  }

  function clearFeedback() {
    els.feedbackText.textContent = "";
    els.feedbackBanner.hidden = true;
  }

  function setHealthStatus(statusState, text) {
    els.healthBadge.dataset.state = statusState;
    els.healthLabel.textContent = text;
  }

  function setBusy(busy) {
    state.busy = busy;
    els.addBtn.disabled = busy;
    els.refreshBtn.disabled = busy;
  }

  async function apiRequest(url, options) {
    let response;
    try {
      response = await fetch(url, Object.assign({ cache: "no-store" }, options));
    } catch (_err) {
      throw new Error("无法连接本地 Todo 服务，请确认服务仍在运行");
    }

    let payload = null;
    try {
      payload = await response.json();
    } catch (_err) {
      payload = null;
    }

    if (!response.ok) {
      const serverMessage =
        payload && typeof payload.error === "string" && payload.error.trim()
          ? payload.error
          : "请求失败（HTTP " + response.status + "）";
      throw new Error(serverMessage);
    }

    return payload;
  }

  function renderStats() {
    const total = Number(state.stats.total) || 0;
    const completed = Number(state.stats.completed) || 0;
    const incomplete = Number(state.stats.incomplete) || 0;
    const percent = total > 0 ? Math.round((completed / total) * 100) : 0;

    els.statTotal.textContent = String(total);
    els.statCompleted.textContent = String(completed);
    els.statIncomplete.textContent = String(incomplete);
    els.progressFill.style.width = percent + "%";
    els.progressCaption.textContent = "完成率 " + percent + "%";
  }

  function getVisibleTasks() {
    if (state.filter === "completed") {
      return state.tasks.filter(function (task) {
        return Boolean(task.done);
      });
    }
    if (state.filter === "incomplete") {
      return state.tasks.filter(function (task) {
        return !task.done;
      });
    }
    return state.tasks;
  }

  function buildTaskElement(task) {
    const item = document.createElement("li");
    item.className = task.done ? "todo-item is-done" : "todo-item";
    item.dataset.taskId = String(task.id);

    const main = document.createElement("div");
    main.className = "todo-main";

    const idBadge = document.createElement("span");
    idBadge.className = "todo-id";
    idBadge.textContent = "#" + task.id;

    const titleEl = document.createElement("span");
    titleEl.className = "todo-title";
    titleEl.textContent = String(task.title);

    const statusPill = document.createElement("span");
    statusPill.className = "status-pill";
    statusPill.textContent = task.done ? "已完成" : "待办";

    main.appendChild(idBadge);
    main.appendChild(titleEl);
    main.appendChild(statusPill);

    const actions = document.createElement("div");
    actions.className = "todo-actions";

    const doneBtn = document.createElement("button");
    doneBtn.type = "button";
    doneBtn.className = "action-btn action-btn--done";
    doneBtn.dataset.action = "done";
    doneBtn.dataset.taskId = String(task.id);
    if (task.done) {
      doneBtn.textContent = "已完成";
      doneBtn.disabled = true;
    } else {
      doneBtn.textContent = "标记完成";
    }

    const deleteBtn = document.createElement("button");
    deleteBtn.type = "button";
    deleteBtn.className = "action-btn action-btn--delete";
    deleteBtn.dataset.action = "delete";
    deleteBtn.dataset.taskId = String(task.id);
    deleteBtn.textContent = "删除";

    actions.appendChild(doneBtn);
    actions.appendChild(deleteBtn);

    item.appendChild(main);
    item.appendChild(actions);
    return item;
  }

  function renderTasks() {
    while (els.todoList.firstChild) {
      els.todoList.removeChild(els.todoList.firstChild);
    }

    const visibleTasks = getVisibleTasks();
    if (visibleTasks.length === 0) {
      if (state.tasks.length === 0) {
        els.emptyTitle.textContent = "当前没有待办任务";
        els.emptyDesc.textContent = "在上方输入一条任务标题，开始记录你的本地工作清单。";
      } else if (state.filter === "completed") {
        els.emptyTitle.textContent = "暂无已完成任务";
        els.emptyDesc.textContent = "完成待办事项后，将在此处显示。";
      } else {
        els.emptyTitle.textContent = "所有任务均已完成";
        els.emptyDesc.textContent = "可以切换至“全部”查看记录，或添加新的待办任务。";
      }
      els.emptyState.hidden = false;
      return;
    }

    els.emptyState.hidden = true;
    const fragment = document.createDocumentFragment();
    visibleTasks.forEach(function (task) {
      fragment.appendChild(buildTaskElement(task));
    });
    els.todoList.appendChild(fragment);
  }

  async function checkHealth() {
    try {
      const data = await apiRequest("/health", { method: "GET" });
      if (data && data.status === "ok") {
        setHealthStatus("ok", "服务正常");
        return true;
      }
      setHealthStatus("error", "状态异常");
      return false;
    } catch (_err) {
      setHealthStatus("error", "服务不可达");
      return false;
    }
  }

  async function loadTodos() {
    const data = await apiRequest("/api/todos", { method: "GET" });
    state.tasks = Array.isArray(data && data.tasks) ? data.tasks : [];
    state.stats =
      data && data.stats && typeof data.stats === "object"
        ? data.stats
        : { total: 0, completed: 0, incomplete: 0 };
    renderStats();
    renderTasks();
  }

  async function handleAddSubmit(event) {
    event.preventDefault();
    if (state.busy) {
      return;
    }

    const title = els.input.value.trim();
    if (!title) {
      showFeedback("请输入非空的任务标题。", "error");
      els.input.focus();
      return;
    }

    clearFeedback();
    setBusy(true);
    try {
      await apiRequest("/api/todos", {
        method: "POST",
        headers: { "Content-Type": "application/json; charset=utf-8" },
        body: JSON.stringify({ title: title }),
      });
      els.input.value = "";
      await loadTodos();
      els.input.focus();
    } catch (err) {
      showFeedback(err.message || "新增任务失败。", "error");
    } finally {
      setBusy(false);
    }
  }

  async function handleListClick(event) {
    const button = event.target.closest("button[data-action]");
    if (!button || button.disabled || state.busy) {
      return;
    }

    const action = button.dataset.action;
    const taskId = button.dataset.taskId;
    if (!taskId) {
      return;
    }

    clearFeedback();
    setBusy(true);
    button.disabled = true;
    try {
      if (action === "done") {
        await apiRequest("/api/todos/" + encodeURIComponent(taskId) + "/done", {
          method: "POST",
        });
      } else if (action === "delete") {
        await apiRequest("/api/todos/" + encodeURIComponent(taskId), {
          method: "DELETE",
        });
      }
      await loadTodos();
    } catch (err) {
      showFeedback(err.message || "操作失败，请稍后重试。", "error");
      button.disabled = false;
    } finally {
      setBusy(false);
    }
  }

  function handleFilterClick(event) {
    const target = event.currentTarget;
    const filter = target.dataset.filter || "all";
    state.filter = filter;

    els.filterButtons.forEach(function (btn) {
      const active = btn.dataset.filter === filter;
      btn.classList.toggle("is-active", active);
      btn.setAttribute("aria-selected", active ? "true" : "false");
    });

    renderTasks();
  }

  async function refreshAll() {
    if (state.busy) {
      return;
    }
    clearFeedback();
    setBusy(true);
    try {
      await checkHealth();
      await loadTodos();
    } catch (err) {
      showFeedback(err.message || "加载任务列表失败。", "error");
    } finally {
      setBusy(false);
    }
  }

  els.form.addEventListener("submit", handleAddSubmit);
  els.todoList.addEventListener("click", handleListClick);
  els.feedbackClose.addEventListener("click", clearFeedback);
  els.refreshBtn.addEventListener("click", refreshAll);
  els.filterButtons.forEach(function (btn) {
    btn.addEventListener("click", handleFilterClick);
  });

  refreshAll();
})();
