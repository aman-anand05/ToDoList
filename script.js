(() => {
  const STORAGE_KEY = "todolist_tasks";
  const GUEST_MODE_KEY = "todolist_guest_mode";

  const input = document.querySelector(".txt");
  const addBtn = document.querySelector(".add");
  const resetBtn = document.querySelector(".reset");
  const list = document.querySelector(".list");
  const installBtn = document.querySelector(".install-btn");

  const userBadge = document.querySelector(".user-badge");
  const navLoginBtn = document.querySelector(".nav-login-btn");
  const navLogoutBtn = document.querySelector(".nav-logout-btn");

  const authCard = document.querySelector(".auth-card");
  const authTabs = document.querySelectorAll(".auth-tab");
  const authHeading = document.querySelector(".auth-heading");
  const authSubtitle = document.querySelector(".auth-subtitle");
  const authForm = document.querySelector(".auth-form");
  const authUsername = document.querySelector("#auth-username");
  const authPassword = document.querySelector("#auth-password");
  const authError = document.querySelector(".auth-error");
  const authSubmit = document.querySelector(".auth-submit");
  const guestBtn = document.querySelector(".guest-btn");

  const todoWorkspace = document.querySelector(".todo-workspace");
  const syncStatus = document.querySelector(".sync-status");

  if (!input || !addBtn || !list || !authCard || !todoWorkspace) {
    return;
  }

  let tasks = [];
  let editingId = null;
  let deferredInstallPrompt = null;
  let currentUser = null;
  let isGuestMode = false;
  let authMode = "login";

  async function apiRequest(url, options = {}) {
    const fetchOptions = {
      method: options.method || "GET",
      credentials: "same-origin",
      headers: {
        "Content-Type": "application/json",
        ...(options.headers || {}),
      },
    };
    if (options.body !== undefined) {
      fetchOptions.body = JSON.stringify(options.body);
    }

    const response = await fetch(url, fetchOptions);
    let data = {};
    try {
      data = await response.json();
    } catch {
      data = {};
    }

    if (!response.ok) {
      const error = new Error(data.error || `Request failed (${response.status})`);
      error.status = response.status;
      throw error;
    }
    return data;
  }

  function loadLocalTasks() {
    try {
      const raw = localStorage.getItem(STORAGE_KEY);
      if (!raw) {
        return [];
      }
      const parsed = JSON.parse(raw);
      if (!Array.isArray(parsed)) {
        return [];
      }
      return parsed.filter(
        (item) =>
          item &&
          typeof item.id === "string" &&
          typeof item.text === "string" &&
          typeof item.completed === "boolean"
      );
    } catch {
      return [];
    }
  }

  function saveLocalTasks() {
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify(tasks));
    } catch {
      // Ignore storage quota or privacy-mode errors.
    }
  }

  function createId() {
    return Date.now().toString(36) + Math.random().toString(36).slice(2, 7);
  }

  function setAuthError(message) {
    if (!authError) {
      return;
    }
    if (!message) {
      authError.textContent = "";
      authError.hidden = true;
      return;
    }
    authError.textContent = message;
    authError.hidden = false;
  }

  function setSyncStatus(message) {
    if (!syncStatus) {
      return;
    }
    if (!message) {
      syncStatus.textContent = "";
      syncStatus.hidden = true;
      return;
    }
    syncStatus.textContent = message;
    syncStatus.hidden = false;
  }

  function setAuthMode(mode) {
    authMode = mode === "register" ? "register" : "login";
    const isRegister = authMode === "register";

    for (const tab of authTabs) {
      const active = tab.dataset.authMode === authMode;
      tab.classList.toggle("is-active", active);
      tab.setAttribute("aria-selected", String(active));
    }

    if (authHeading) {
      authHeading.textContent = isRegister ? "Create an account" : "Log in to ToDoList";
    }
    if (authSubtitle) {
      authSubtitle.textContent = isRegister
        ? "Create a user account to store your tasks in the database."
        : "Sign in to sync your tasks with the database.";
    }
    if (authSubmit) {
      authSubmit.textContent = isRegister ? "Create account" : "Log in";
    }
    if (authPassword) {
      authPassword.setAttribute(
        "autocomplete",
        isRegister ? "new-password" : "current-password"
      );
    }
    setAuthError("");
  }

  function updateUIState() {
    const showWorkspace = Boolean(currentUser) || isGuestMode;
    authCard.hidden = showWorkspace;
    todoWorkspace.hidden = !showWorkspace;

    if (userBadge) {
      if (currentUser) {
        userBadge.textContent = `@${currentUser.username}`;
        userBadge.hidden = false;
      } else if (isGuestMode) {
        userBadge.textContent = "Guest (local)";
        userBadge.hidden = false;
      } else {
        userBadge.textContent = "";
        userBadge.hidden = true;
      }
    }

    if (navLoginBtn) {
      navLoginBtn.hidden = Boolean(currentUser) || !isGuestMode;
    }
    if (navLogoutBtn) {
      navLogoutBtn.hidden = !currentUser;
    }
  }

  function enterGuestMode() {
    currentUser = null;
    isGuestMode = true;
    try {
      sessionStorage.setItem(GUEST_MODE_KEY, "1");
    } catch {
      // Ignore sessionStorage errors.
    }
    editingId = null;
    setAuthError("");
    setSyncStatus("");
    tasks = loadLocalTasks();
    updateUIState();
    renderTasks();
    input.focus();
  }

  function showAuthScreen(message = "") {
    currentUser = null;
    isGuestMode = false;
    try {
      sessionStorage.removeItem(GUEST_MODE_KEY);
    } catch {
      // Ignore sessionStorage errors.
    }
    editingId = null;
    tasks = [];
    setSyncStatus("");
    setAuthError(message);
    updateUIState();
    if (authUsername) {
      authUsername.focus();
    }
  }

  function handleApiError(error) {
    if (error && error.status === 401) {
      showAuthScreen("Your session expired. Please log in again.");
      return;
    }
    setSyncStatus(error ? error.message : "Could not reach the backend server.");
  }

  async function loadServerTasks() {
    setSyncStatus("");
    const data = await apiRequest("/api/tasks");
    tasks = Array.isArray(data.tasks) ? data.tasks : [];
    renderTasks();
  }

  function createButton(label, action) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "todo-btn";
    btn.dataset.action = action;
    btn.textContent = label;
    return btn;
  }

  function createTaskElement(task) {
    const item = document.createElement("div");
    item.className = task.completed ? "todo-item completed" : "todo-item";
    item.dataset.id = task.id;

    const checkbox = document.createElement("input");
    checkbox.type = "checkbox";
    checkbox.className = "todo-checkbox";
    checkbox.checked = task.completed;
    checkbox.setAttribute("aria-label", `Mark "${task.text}" as completed`);
    item.appendChild(checkbox);

    const actions = document.createElement("div");
    actions.className = "todo-actions";

    if (editingId === task.id) {
      const editInput = document.createElement("input");
      editInput.type = "text";
      editInput.className = "todo-edit-input";
      editInput.value = task.text;
      editInput.setAttribute("aria-label", "Edit task");

      item.appendChild(editInput);
      actions.appendChild(createButton("Save", "save"));
      actions.appendChild(createButton("Cancel", "cancel"));
    } else {
      const span = document.createElement("span");
      span.className = "todo-text";
      span.textContent = task.text;

      item.appendChild(span);
      actions.appendChild(createButton("Edit", "edit"));
      actions.appendChild(createButton("Delete", "delete"));
    }

    item.appendChild(actions);
    return item;
  }

  function renderTasks() {
    list.innerHTML = "";

    if (tasks.length === 0) {
      const empty = document.createElement("p");
      empty.className = "todo-empty";
      empty.textContent = "No tasks yet. Add one above!";
      list.appendChild(empty);
      return;
    }

    const fragment = document.createDocumentFragment();
    for (const task of tasks) {
      fragment.appendChild(createTaskElement(task));
    }
    list.appendChild(fragment);

    if (editingId !== null) {
      const activeEditInput = list.querySelector(".todo-edit-input");
      if (activeEditInput) {
        activeEditInput.focus();
        activeEditInput.setSelectionRange(
          activeEditInput.value.length,
          activeEditInput.value.length
        );
      }
    }
  }

  async function addTask() {
    const text = input.value.trim();
    if (!text) {
      input.focus();
      return;
    }

    setSyncStatus("");

    if (currentUser) {
      try {
        const data = await apiRequest("/api/tasks", {
          method: "POST",
          body: { text, completed: false },
        });
        tasks.push(data.task);
        renderTasks();
        input.value = "";
        input.focus();
      } catch (error) {
        handleApiError(error);
      }
      return;
    }

    tasks.push({
      id: createId(),
      text,
      completed: false,
    });
    saveLocalTasks();
    renderTasks();
    input.value = "";
    input.focus();
  }

  async function toggleTask(id) {
    const task = tasks.find((t) => t.id === id);
    if (!task) {
      return;
    }

    const nextCompleted = !task.completed;
    setSyncStatus("");

    if (currentUser) {
      try {
        const data = await apiRequest(`/api/tasks/${encodeURIComponent(id)}`, {
          method: "PATCH",
          body: { completed: nextCompleted },
        });
        const idx = tasks.findIndex((t) => t.id === id);
        if (idx !== -1 && data.task) {
          tasks[idx] = data.task;
        }
        renderTasks();
      } catch (error) {
        renderTasks();
        handleApiError(error);
      }
      return;
    }

    task.completed = nextCompleted;
    saveLocalTasks();
    renderTasks();
  }

  async function deleteTask(id) {
    setSyncStatus("");

    if (currentUser) {
      try {
        await apiRequest(`/api/tasks/${encodeURIComponent(id)}`, {
          method: "DELETE",
        });
        tasks = tasks.filter((t) => t.id !== id);
        if (editingId === id) {
          editingId = null;
        }
        renderTasks();
      } catch (error) {
        handleApiError(error);
      }
      return;
    }

    tasks = tasks.filter((t) => t.id !== id);
    if (editingId === id) {
      editingId = null;
    }
    saveLocalTasks();
    renderTasks();
  }

  async function saveEditedTask(id, item) {
    const editInput = item.querySelector(".todo-edit-input");
    if (!editInput) {
      return;
    }
    const nextText = editInput.value.trim();
    if (!nextText) {
      editInput.focus();
      return;
    }

    setSyncStatus("");

    if (currentUser) {
      try {
        const data = await apiRequest(`/api/tasks/${encodeURIComponent(id)}`, {
          method: "PATCH",
          body: { text: nextText },
        });
        const idx = tasks.findIndex((t) => t.id === id);
        if (idx !== -1 && data.task) {
          tasks[idx] = data.task;
        }
        editingId = null;
        renderTasks();
      } catch (error) {
        handleApiError(error);
      }
      return;
    }

    const task = tasks.find((t) => t.id === id);
    if (task) {
      task.text = nextText;
    }
    editingId = null;
    saveLocalTasks();
    renderTasks();
  }

  async function resetTasks() {
    setSyncStatus("");

    if (currentUser) {
      try {
        await apiRequest("/api/tasks", { method: "DELETE" });
        tasks = [];
        editingId = null;
        input.value = "";
        renderTasks();
        input.focus();
      } catch (error) {
        handleApiError(error);
      }
      return;
    }

    tasks = [];
    editingId = null;
    input.value = "";
    saveLocalTasks();
    renderTasks();
    input.focus();
  }

  function setupAuth() {
    for (const tab of authTabs) {
      tab.addEventListener("click", () => {
        setAuthMode(tab.dataset.authMode);
      });
    }

    if (authForm) {
      authForm.addEventListener("submit", async (event) => {
        event.preventDefault();
        setAuthError("");

        const username = authUsername ? authUsername.value.trim() : "";
        const password = authPassword ? authPassword.value : "";

        if (username.length < 3) {
          setAuthError("Username must be at least 3 characters.");
          if (authUsername) authUsername.focus();
          return;
        }
        if (password.length < 6) {
          setAuthError("Password must be at least 6 characters.");
          if (authPassword) authPassword.focus();
          return;
        }

        const endpoint =
          authMode === "register" ? "/api/auth/register" : "/api/auth/login";

        if (authSubmit) {
          authSubmit.disabled = true;
        }

        try {
          const data = await apiRequest(endpoint, {
            method: "POST",
            body: { username, password },
          });
          currentUser = data.user;
          isGuestMode = false;
          try {
            sessionStorage.removeItem(GUEST_MODE_KEY);
          } catch {
            // Ignore sessionStorage errors.
          }
          if (authPassword) {
            authPassword.value = "";
          }
          updateUIState();
          await loadServerTasks();
          input.focus();
        } catch (error) {
          setAuthError(error.message || "Authentication failed.");
        } finally {
          if (authSubmit) {
            authSubmit.disabled = false;
          }
        }
      });
    }

    if (guestBtn) {
      guestBtn.addEventListener("click", enterGuestMode);
    }

    if (navLoginBtn) {
      navLoginBtn.addEventListener("click", () => {
        showAuthScreen();
      });
    }

    if (navLogoutBtn) {
      navLogoutBtn.addEventListener("click", async () => {
        try {
          await apiRequest("/api/auth/logout", { method: "POST" });
        } catch {
          // Clear client session state even if network request fails.
        }
        showAuthScreen();
      });
    }
  }

  async function initSession() {
    setAuthMode("login");

    let savedGuestMode = false;
    try {
      savedGuestMode = sessionStorage.getItem(GUEST_MODE_KEY) === "1";
    } catch {
      savedGuestMode = false;
    }

    try {
      const data = await apiRequest("/api/auth/me");
      if (data.authenticated && data.user) {
        currentUser = data.user;
        isGuestMode = false;
        updateUIState();
        await loadServerTasks();
        return;
      }
    } catch {
      if (savedGuestMode) {
        enterGuestMode();
        return;
      }
      showAuthScreen(
        "Backend server unreachable. You can still continue as Guest locally."
      );
      return;
    }

    if (savedGuestMode) {
      enterGuestMode();
    } else {
      showAuthScreen();
    }
  }

  function setupPwa() {
    if (typeof window !== "undefined" && "serviceWorker" in navigator) {
      window.addEventListener("load", () => {
        navigator.serviceWorker.register("./sw.js").catch(() => {
          // Ignore registration errors on unsupported schemes (e.g. file://).
        });
      });
    }

    if (typeof window === "undefined" || !installBtn) {
      return;
    }

    window.addEventListener("beforeinstallprompt", (event) => {
      event.preventDefault();
      deferredInstallPrompt = event;
      installBtn.hidden = false;
    });

    installBtn.addEventListener("click", async () => {
      if (!deferredInstallPrompt) {
        return;
      }
      deferredInstallPrompt.prompt();
      try {
        await deferredInstallPrompt.userChoice;
      } catch {
        // Ignore userChoice errors.
      }
      deferredInstallPrompt = null;
      installBtn.hidden = true;
    });

    window.addEventListener("appinstalled", () => {
      deferredInstallPrompt = null;
      installBtn.hidden = true;
    });
  }

  function setupMobileMenu() {
    const header = document.querySelector(".header");
    const menuToggle = document.querySelector(".menu-toggle");
    const menu = document.querySelector(".header .menu");

    if (!menuToggle || !menu) {
      return;
    }

    function setMenuOpen(isOpen) {
      menu.classList.toggle("is-open", isOpen);
      menuToggle.setAttribute("aria-expanded", String(isOpen));
    }

    menuToggle.addEventListener("click", () => {
      const isOpen = menuToggle.getAttribute("aria-expanded") === "true";
      setMenuOpen(!isOpen);
    });

    menu.addEventListener("click", (event) => {
      if (event.target.closest("a, button")) {
        setMenuOpen(false);
      }
    });

    document.addEventListener("click", (event) => {
      if (
        menu.classList.contains("is-open") &&
        header &&
        !header.contains(event.target)
      ) {
        setMenuOpen(false);
      }
    });

    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape" && menu.classList.contains("is-open")) {
        const wasInsideMenu = menu.contains(document.activeElement);
        setMenuOpen(false);
        if (wasInsideMenu) {
          menuToggle.focus();
        }
      }
    });

    const desktopMedia = window.matchMedia("(min-width: 601px)");
    const handleViewportChange = (event) => {
      if (event.matches) {
        setMenuOpen(false);
      }
    };

    if (typeof desktopMedia.addEventListener === "function") {
      desktopMedia.addEventListener("change", handleViewportChange);
    } else if (typeof desktopMedia.addListener === "function") {
      desktopMedia.addListener(handleViewportChange);
    }
  }

  list.addEventListener("change", (event) => {
    if (!event.target.classList.contains("todo-checkbox")) {
      return;
    }
    const item = event.target.closest(".todo-item");
    if (item) {
      toggleTask(item.dataset.id);
    }
  });

  list.addEventListener("click", (event) => {
    const button = event.target.closest("button[data-action]");
    if (!button) {
      return;
    }
    const item = button.closest(".todo-item");
    if (!item) {
      return;
    }

    const { id } = item.dataset;
    const { action } = button.dataset;

    if (action === "delete") {
      deleteTask(id);
    } else if (action === "edit") {
      editingId = id;
      renderTasks();
    } else if (action === "save") {
      saveEditedTask(id, item);
    } else if (action === "cancel") {
      editingId = null;
      renderTasks();
    }
  });

  list.addEventListener("dblclick", (event) => {
    if (!event.target.classList.contains("todo-text")) {
      return;
    }
    const item = event.target.closest(".todo-item");
    if (item) {
      editingId = item.dataset.id;
      renderTasks();
    }
  });

  list.addEventListener("keydown", (event) => {
    if (!event.target.classList.contains("todo-edit-input")) {
      return;
    }
    const item = event.target.closest(".todo-item");
    if (!item) {
      return;
    }

    if (event.key === "Enter") {
      saveEditedTask(item.dataset.id, item);
    } else if (event.key === "Escape") {
      editingId = null;
      renderTasks();
    }
  });

  addBtn.addEventListener("click", addTask);
  input.addEventListener("keydown", (event) => {
    if (event.key === "Enter") {
      addTask();
    }
  });

  if (resetBtn) {
    resetBtn.addEventListener("click", resetTasks);
  }

  setupAuth();
  setupMobileMenu();
  setupPwa();
  initSession();
})();
