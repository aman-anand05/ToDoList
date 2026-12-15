(() => {
  const { apiRequest, setupMobileMenu, setupPwa, formatDate } = window.ToDoApp || {};
  if (!apiRequest) {
    return;
  }

  const userBadge = document.querySelector(".user-badge");
  const navLogoutBtn = document.querySelector(".nav-logout-btn");

  const gateSection = document.querySelector(".admin-gate");
  const gateHeading = document.querySelector(".admin-gate-heading");
  const gateSubtitle = document.querySelector(".admin-gate-subtitle");
  const authForm = document.querySelector(".admin-auth-form");
  const usernameInput = document.querySelector("#admin-username");
  const passwordInput = document.querySelector("#admin-password");
  const authError = document.querySelector(".admin-auth-error");
  const authSubmit = document.querySelector(".admin-auth-submit");
  const deniedActions = document.querySelector(".admin-denied-actions");
  const switchAccountBtn = document.querySelector(".switch-account-btn");

  const dashboard = document.querySelector(".admin-dashboard");
  const statusBanner = document.querySelector(".admin-status-banner");
  const refreshBtn = document.querySelector(".admin-refresh-btn");
  const tabButtons = document.querySelectorAll("[data-admin-tab]");
  const panels = document.querySelectorAll("[data-admin-panel]");
  const messageFilterSelect = document.querySelector(".message-status-filter");

  const messagesList = document.querySelector(".admin-messages-list");
  const usersList = document.querySelector(".admin-users-list");
  const tasksList = document.querySelector(".admin-tasks-list");

  let currentUser = null;
  let gateMode = "login"; // "setup" | "login" | "denied"
  let activeTab = "messages";

  function setAuthError(msg) {
    if (!authError) return;
    authError.textContent = msg || "";
    authError.hidden = !msg;
  }

  function setStatusBanner(msg) {
    if (!statusBanner) return;
    statusBanner.textContent = msg || "";
    statusBanner.hidden = !msg;
  }

  function updateHeader() {
    if (userBadge) {
      if (currentUser) {
        userBadge.textContent =
          currentUser.role === "admin"
            ? `@${currentUser.username} (Admin)`
            : `@${currentUser.username}`;
        userBadge.hidden = false;
      } else {
        userBadge.textContent = "";
        userBadge.hidden = true;
      }
    }
    if (navLogoutBtn) {
      navLogoutBtn.hidden = !currentUser;
    }
  }

  function setActiveTab(tabName) {
    activeTab = tabName;
    for (const btn of tabButtons) {
      const selected = btn.dataset.adminTab === activeTab;
      btn.classList.toggle("is-active", selected);
      btn.setAttribute("aria-selected", String(selected));
    }
    for (const panel of panels) {
      panel.hidden = panel.dataset.adminPanel !== activeTab;
    }
  }

  function showGate(mode, message = "") {
    gateMode = mode;
    if (dashboard) dashboard.hidden = true;
    if (gateSection) gateSection.hidden = false;
    setAuthError(message);

    if (mode === "setup") {
      if (gateHeading) gateHeading.textContent = "Initialize Admin Account";
      if (gateSubtitle) {
        gateSubtitle.textContent =
          "No admin account exists yet. Create the primary administrator account to unlock the dashboard.";
      }
      if (authSubmit) authSubmit.textContent = "Create Admin Account";
      if (passwordInput) passwordInput.setAttribute("autocomplete", "new-password");
      if (authForm) authForm.hidden = false;
      if (deniedActions) deniedActions.hidden = true;
    } else if (mode === "denied") {
      if (gateHeading) gateHeading.textContent = "Admin Access Required";
      if (gateSubtitle) {
        gateSubtitle.textContent = currentUser
          ? `Signed in as @${currentUser.username} (${currentUser.role}). Only administrators can open this dashboard.`
          : "Only administrators can open this dashboard.";
      }
      if (authForm) authForm.hidden = true;
      if (deniedActions) deniedActions.hidden = false;
    } else {
      if (gateHeading) gateHeading.textContent = "Admin Sign In";
      if (gateSubtitle) {
        gateSubtitle.textContent = "Sign in with an administrator account to manage users and messages.";
      }
      if (authSubmit) authSubmit.textContent = "Sign In";
      if (passwordInput) passwordInput.setAttribute("autocomplete", "current-password");
      if (authForm) authForm.hidden = false;
      if (deniedActions) deniedActions.hidden = true;
    }
  }

  function renderStats(stats) {
    if (!stats) return;
    const setStat = (key, value) => {
      const el = document.querySelector(`[data-stat="${key}"]`);
      if (el) el.textContent = String(value ?? 0);
    };
    setStat("total_users", stats.total_users);
    setStat("total_tasks", stats.total_tasks);
    setStat("total_messages", stats.total_messages);

    const adminsMeta = document.querySelector('[data-stat-meta="admins"]');
    if (adminsMeta) {
      adminsMeta.textContent = `${stats.total_admins} admin${stats.total_admins === 1 ? "" : "s"}`;
    }
    const tasksMeta = document.querySelector('[data-stat-meta="tasks"]');
    if (tasksMeta) {
      tasksMeta.textContent = `${stats.completed_tasks} done · ${stats.pending_tasks} pending`;
    }
    const msgsMeta = document.querySelector('[data-stat-meta="messages"]');
    if (msgsMeta) {
      msgsMeta.textContent = `${stats.new_messages} new · ${stats.in_progress_messages} in progress`;
    }
  }

  function renderMessages(messages) {
    if (!messagesList) return;
    messagesList.innerHTML = "";

    if (!messages || messages.length === 0) {
      const empty = document.createElement("p");
      empty.className = "todo-empty";
      empty.textContent = "No contact messages match this filter.";
      messagesList.appendChild(empty);
      return;
    }

    const fragment = document.createDocumentFragment();
    for (const msg of messages) {
      const card = document.createElement("article");
      card.className = "message-card admin-item-card";

      const top = document.createElement("div");
      top.className = "message-card-top";

      const subject = document.createElement("strong");
      subject.className = "message-subject";
      subject.textContent = `#${msg.id} · ${msg.subject}`;

      const badge = document.createElement("span");
      badge.className = `status-pill status-${msg.status}`;
      badge.textContent =
        msg.status === "in_progress"
          ? "In Progress"
          : msg.status === "resolved"
            ? "Resolved"
            : "New";

      top.appendChild(subject);
      top.appendChild(badge);
      card.appendChild(top);

      const meta = document.createElement("p");
      meta.className = "message-meta";
      const userTag = msg.username ? ` · Account: @${msg.username}` : " · Visitor";
      meta.textContent = `From ${msg.name} <${msg.email}>${userTag} · ${formatDate(msg.created_at)}`;
      card.appendChild(meta);

      const body = document.createElement("p");
      body.className = "message-body";
      body.textContent = msg.message;
      card.appendChild(body);

      const controls = document.createElement("div");
      controls.className = "admin-msg-controls";

      const statusSelect = document.createElement("select");
      statusSelect.className = "filter-select";
      statusSelect.setAttribute("aria-label", `Status for message #${msg.id}`);
      for (const [val, label] of [
        ["new", "New"],
        ["in_progress", "In Progress"],
        ["resolved", "Resolved"],
      ]) {
        const opt = document.createElement("option");
        opt.value = val;
        opt.textContent = label;
        opt.selected = msg.status === val;
        statusSelect.appendChild(opt);
      }

      const noteInput = document.createElement("input");
      noteInput.type = "text";
      noteInput.className = "auth-input admin-note-input";
      noteInput.placeholder = "Add admin note or response...";
      noteInput.value = msg.admin_note || "";
      noteInput.maxLength = 1000;
      noteInput.setAttribute("aria-label", `Admin note for message #${msg.id}`);

      const saveBtn = document.createElement("button");
      saveBtn.type = "button";
      saveBtn.className = "todo-btn";
      saveBtn.textContent = "Save";
      saveBtn.addEventListener("click", async () => {
        saveBtn.disabled = true;
        setStatusBanner("");
        try {
          await apiRequest(`/api/admin/messages/${msg.id}`, {
            method: "PATCH",
            body: {
              status: statusSelect.value,
              admin_note: noteInput.value,
            },
          });
          await loadOverview();
        } catch (error) {
          setStatusBanner(error.message || "Could not update message.");
        } finally {
          saveBtn.disabled = false;
        }
      });

      const deleteBtn = document.createElement("button");
      deleteBtn.type = "button";
      deleteBtn.className = "todo-btn danger-btn";
      deleteBtn.textContent = "Delete";
      deleteBtn.addEventListener("click", async () => {
        deleteBtn.disabled = true;
        setStatusBanner("");
        try {
          await apiRequest(`/api/admin/messages/${msg.id}`, { method: "DELETE" });
          await loadOverview();
        } catch (error) {
          setStatusBanner(error.message || "Could not delete message.");
          deleteBtn.disabled = false;
        }
      });

      controls.appendChild(statusSelect);
      controls.appendChild(noteInput);
      controls.appendChild(saveBtn);
      controls.appendChild(deleteBtn);
      card.appendChild(controls);

      fragment.appendChild(card);
    }
    messagesList.appendChild(fragment);
  }

  function renderUsers(users) {
    if (!usersList) return;
    usersList.innerHTML = "";

    if (!users || users.length === 0) {
      const empty = document.createElement("p");
      empty.className = "todo-empty";
      empty.textContent = "No registered users.";
      usersList.appendChild(empty);
      return;
    }

    const fragment = document.createDocumentFragment();
    for (const user of users) {
      const card = document.createElement("article");
      card.className = "admin-row-card";

      const info = document.createElement("div");
      info.className = "admin-row-info";

      const titleLine = document.createElement("div");
      titleLine.className = "admin-row-title";

      const nameEl = document.createElement("strong");
      nameEl.textContent = `@${user.username}`;
      titleLine.appendChild(nameEl);

      const rolePill = document.createElement("span");
      rolePill.className =
        user.role === "admin" ? "status-pill status-in_progress" : "status-pill status-resolved";
      rolePill.textContent = user.role;
      titleLine.appendChild(rolePill);

      if (currentUser && user.id === currentUser.id) {
        const you = document.createElement("span");
        you.className = "you-tag";
        you.textContent = "(You)";
        titleLine.appendChild(you);
      }

      const meta = document.createElement("p");
      meta.className = "message-meta";
      meta.textContent = `ID #${user.id} · ${user.completed_count}/${user.task_count} tasks done · ${user.message_count} messages · Joined ${formatDate(user.created_at)}`;

      info.appendChild(titleLine);
      info.appendChild(meta);
      card.appendChild(info);

      const actions = document.createElement("div");
      actions.className = "todo-actions";

      const isSelf = Boolean(currentUser && user.id === currentUser.id);
      const nextRole = user.role === "admin" ? "user" : "admin";

      const roleBtn = document.createElement("button");
      roleBtn.type = "button";
      roleBtn.className = "todo-btn";
      roleBtn.textContent = nextRole === "admin" ? "Make Admin" : "Make User";
      roleBtn.disabled = isSelf;
      roleBtn.addEventListener("click", async () => {
        roleBtn.disabled = true;
        setStatusBanner("");
        try {
          await apiRequest(`/api/admin/users/${user.id}`, {
            method: "PATCH",
            body: { role: nextRole },
          });
          await loadOverview();
        } catch (error) {
          setStatusBanner(error.message || "Could not update user role.");
          roleBtn.disabled = isSelf;
        }
      });

      const delBtn = document.createElement("button");
      delBtn.type = "button";
      delBtn.className = "todo-btn danger-btn";
      delBtn.textContent = "Delete";
      delBtn.disabled = isSelf;
      delBtn.addEventListener("click", async () => {
        delBtn.disabled = true;
        setStatusBanner("");
        try {
          await apiRequest(`/api/admin/users/${user.id}`, { method: "DELETE" });
          await loadOverview();
        } catch (error) {
          setStatusBanner(error.message || "Could not delete user.");
          delBtn.disabled = isSelf;
        }
      });

      actions.appendChild(roleBtn);
      actions.appendChild(delBtn);
      card.appendChild(actions);

      fragment.appendChild(card);
    }
    usersList.appendChild(fragment);
  }

  function renderTasks(tasks) {
    if (!tasksList) return;
    tasksList.innerHTML = "";

    if (!tasks || tasks.length === 0) {
      const empty = document.createElement("p");
      empty.className = "todo-empty";
      empty.textContent = "No tasks created by users yet.";
      tasksList.appendChild(empty);
      return;
    }

    const fragment = document.createDocumentFragment();
    for (const task of tasks) {
      const card = document.createElement("article");
      card.className = "admin-row-card";

      const info = document.createElement("div");
      info.className = "admin-row-info";

      const titleLine = document.createElement("div");
      titleLine.className = "admin-row-title";

      const textEl = document.createElement("strong");
      textEl.className = task.completed ? "task-done-text" : "";
      textEl.textContent = task.text;
      titleLine.appendChild(textEl);

      const statusEl = document.createElement("span");
      statusEl.className = task.completed
        ? "status-pill status-resolved"
        : "status-pill status-new";
      statusEl.textContent = task.completed ? "Completed" : "Pending";
      titleLine.appendChild(statusEl);

      const meta = document.createElement("p");
      meta.className = "message-meta";
      meta.textContent = `Owner: @${task.username} · Updated ${formatDate(task.updated_at)}`;

      info.appendChild(titleLine);
      info.appendChild(meta);
      card.appendChild(info);

      const actions = document.createElement("div");
      actions.className = "todo-actions";

      const delBtn = document.createElement("button");
      delBtn.type = "button";
      delBtn.className = "todo-btn danger-btn";
      delBtn.textContent = "Delete";
      delBtn.addEventListener("click", async () => {
        delBtn.disabled = true;
        setStatusBanner("");
        try {
          await apiRequest(`/api/admin/tasks/${encodeURIComponent(task.id)}`, {
            method: "DELETE",
          });
          await loadOverview();
        } catch (error) {
          setStatusBanner(error.message || "Could not delete task.");
          delBtn.disabled = false;
        }
      });

      actions.appendChild(delBtn);
      card.appendChild(actions);
      fragment.appendChild(card);
    }
    tasksList.appendChild(fragment);
  }

  async function loadOverview() {
    setStatusBanner("");
    const filter = messageFilterSelect ? messageFilterSelect.value : "all";
    const data = await apiRequest(
      `/api/admin/overview?message_status=${encodeURIComponent(filter)}`
    );
    renderStats(data.stats);
    renderMessages(data.messages);
    renderUsers(data.users);
    renderTasks(data.tasks);
  }

  async function showDashboard() {
    if (gateSection) gateSection.hidden = true;
    if (dashboard) dashboard.hidden = false;
    try {
      await loadOverview();
    } catch (error) {
      if (error && (error.status === 401 || error.status === 403)) {
        await init();
        return;
      }
      setStatusBanner(error.message || "Failed to load admin overview.");
    }
  }

  async function init() {
    try {
      const status = await apiRequest("/api/admin/status");
      currentUser = status.user || null;
      updateHeader();

      if (!status.has_admin) {
        showGate("setup");
        return;
      }
      if (!currentUser) {
        showGate("login");
        return;
      }
      if (!status.is_admin) {
        showGate("denied");
        return;
      }
      await showDashboard();
    } catch (error) {
      showGate("login", error.message || "Unable to reach backend server.");
    }
  }

  if (authForm) {
    authForm.addEventListener("submit", async (event) => {
      event.preventDefault();
      setAuthError("");

      const username = usernameInput ? usernameInput.value.trim() : "";
      const password = passwordInput ? passwordInput.value : "";

      if (username.length < 3) {
        setAuthError("Username must be at least 3 characters.");
        if (usernameInput) usernameInput.focus();
        return;
      }
      if (password.length < 6) {
        setAuthError("Password must be at least 6 characters.");
        if (passwordInput) passwordInput.focus();
        return;
      }

      if (authSubmit) authSubmit.disabled = true;

      try {
        const endpoint = gateMode === "setup" ? "/api/admin/setup" : "/api/auth/login";
        const data = await apiRequest(endpoint, {
          method: "POST",
          body: { username, password },
        });
        currentUser = data.user;
        updateHeader();
        if (passwordInput) passwordInput.value = "";

        if (currentUser.role !== "admin") {
          showGate("denied");
          return;
        }
        await showDashboard();
      } catch (error) {
        setAuthError(error.message || "Authentication failed.");
      } finally {
        if (authSubmit) authSubmit.disabled = false;
      }
    });
  }

  async function logoutAndRefreshGate() {
    try {
      await apiRequest("/api/auth/logout", { method: "POST" });
    } catch {
      // Ignore network errors on logout.
    }
    currentUser = null;
    updateHeader();
    await init();
  }

  if (switchAccountBtn) {
    switchAccountBtn.addEventListener("click", logoutAndRefreshGate);
  }
  if (navLogoutBtn) {
    navLogoutBtn.addEventListener("click", logoutAndRefreshGate);
  }
  if (refreshBtn) {
    refreshBtn.addEventListener("click", () => {
      loadOverview().catch((err) => setStatusBanner(err.message));
    });
  }
  if (messageFilterSelect) {
    messageFilterSelect.addEventListener("change", () => {
      loadOverview().catch((err) => setStatusBanner(err.message));
    });
  }
  for (const btn of tabButtons) {
    btn.addEventListener("click", () => {
      setActiveTab(btn.dataset.adminTab);
    });
  }

  setupMobileMenu();
  setupPwa();
  setActiveTab("messages");
  init();
})();
