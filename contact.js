(() => {
  const { apiRequest, setupMobileMenu, setupPwa, formatDate } = window.ToDoApp || {};
  if (!apiRequest) {
    return;
  }

  const form = document.querySelector(".contact-form");
  const nameInput = document.querySelector("#contact-name");
  const emailInput = document.querySelector("#contact-email");
  const subjectInput = document.querySelector("#contact-subject");
  const messageInput = document.querySelector("#contact-message");
  const errorBox = document.querySelector(".contact-error");
  const successBox = document.querySelector(".contact-success");
  const submitBtn = document.querySelector(".contact-submit");

  const userBadge = document.querySelector(".user-badge");
  const navLogoutBtn = document.querySelector(".nav-logout-btn");
  const myMessagesSection = document.querySelector(".my-messages-section");
  const myMessagesList = document.querySelector(".my-messages-list");
  const refreshMineBtn = document.querySelector(".refresh-mine-btn");

  let currentUser = null;

  function setError(message) {
    if (!errorBox) return;
    errorBox.textContent = message || "";
    errorBox.hidden = !message;
  }

  function setSuccess(message) {
    if (!successBox) return;
    successBox.textContent = message || "";
    successBox.hidden = !message;
  }

  function statusLabel(status) {
    if (status === "in_progress") return "In Progress";
    if (status === "resolved") return "Resolved";
    return "New";
  }

  function renderMyMessages(messages) {
    if (!myMessagesList) return;
    myMessagesList.innerHTML = "";

    if (!messages || messages.length === 0) {
      const empty = document.createElement("p");
      empty.className = "todo-empty";
      empty.textContent = "You haven't sent any messages yet.";
      myMessagesList.appendChild(empty);
      return;
    }

    const fragment = document.createDocumentFragment();
    for (const msg of messages) {
      const card = document.createElement("article");
      card.className = "message-card";

      const top = document.createElement("div");
      top.className = "message-card-top";

      const title = document.createElement("strong");
      title.className = "message-subject";
      title.textContent = msg.subject;

      const badge = document.createElement("span");
      badge.className = `status-pill status-${msg.status}`;
      badge.textContent = statusLabel(msg.status);

      top.appendChild(title);
      top.appendChild(badge);
      card.appendChild(top);

      const meta = document.createElement("p");
      meta.className = "message-meta";
      meta.textContent = `Sent ${formatDate(msg.created_at)}`;
      card.appendChild(meta);

      const body = document.createElement("p");
      body.className = "message-body";
      body.textContent = msg.message;
      card.appendChild(body);

      if (msg.admin_note) {
        const note = document.createElement("p");
        note.className = "admin-reply-note";
        note.textContent = `Admin note: ${msg.admin_note}`;
        card.appendChild(note);
      }

      fragment.appendChild(card);
    }

    myMessagesList.appendChild(fragment);
  }

  async function loadMyMessages() {
    if (!currentUser || !myMessagesSection) {
      return;
    }
    try {
      const data = await apiRequest("/api/contact/mine");
      renderMyMessages(data.messages || []);
    } catch {
      // Keep UI quiet on transient failure.
    }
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
    if (myMessagesSection) {
      myMessagesSection.hidden = !currentUser;
    }
  }

  async function init() {
    try {
      const me = await apiRequest("/api/auth/me");
      if (me.authenticated && me.user) {
        currentUser = me.user;
        if (nameInput && !nameInput.value.trim()) {
          nameInput.value = currentUser.username;
        }
        updateHeader();
        await loadMyMessages();
        return;
      }
    } catch {
      // Allow anonymous contact form usage when not authenticated.
    }
    currentUser = null;
    updateHeader();
  }

  if (form) {
    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      setError("");
      setSuccess("");

      const name = nameInput ? nameInput.value.trim() : "";
      const email = emailInput ? emailInput.value.trim() : "";
      const subject = subjectInput ? subjectInput.value.trim() : "";
      const message = messageInput ? messageInput.value.trim() : "";

      if (!name) {
        setError("Please enter your name.");
        if (nameInput) nameInput.focus();
        return;
      }
      if (!email) {
        setError("Please enter your email address.");
        if (emailInput) emailInput.focus();
        return;
      }
      if (subject.length < 2) {
        setError("Subject must be at least 2 characters.");
        if (subjectInput) subjectInput.focus();
        return;
      }
      if (message.length < 5) {
        setError("Message must be at least 5 characters.");
        if (messageInput) messageInput.focus();
        return;
      }

      if (submitBtn) submitBtn.disabled = true;

      try {
        const data = await apiRequest("/api/contact", {
          method: "POST",
          body: { name, email, subject, message },
        });
        setSuccess(
          `Message #${data.contact.id} sent! Thank you for reaching out.`
        );
        if (subjectInput) subjectInput.value = "";
        if (messageInput) messageInput.value = "";
        if (currentUser) {
          await loadMyMessages();
        }
      } catch (error) {
        setError(error.message || "Failed to send message.");
      } finally {
        if (submitBtn) submitBtn.disabled = false;
      }
    });
  }

  if (refreshMineBtn) {
    refreshMineBtn.addEventListener("click", loadMyMessages);
  }

  if (navLogoutBtn) {
    navLogoutBtn.addEventListener("click", async () => {
      try {
        await apiRequest("/api/auth/logout", { method: "POST" });
      } catch {
        // Ignore network errors on logout.
      }
      currentUser = null;
      updateHeader();
    });
  }

  setupMobileMenu();
  setupPwa();
  init();
})();
