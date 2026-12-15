(() => {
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

  function getPwaBannerHost() {
    let host = document.querySelector(".pwa-banners");
    if (host) {
      return host;
    }
    host = document.createElement("div");
    host.className = "pwa-banners";
    host.setAttribute("aria-live", "polite");
    const main = document.querySelector("main.app");
    if (main) {
      main.prepend(host);
    } else {
      document.body.prepend(host);
    }
    return host;
  }

  function setupNetworkBanner() {
    if (typeof window === "undefined") {
      return;
    }
    let offlineBanner = null;

    function syncOfflineBanner() {
      const isOffline = navigator.onLine === false;
      if (isOffline) {
        if (!offlineBanner) {
          offlineBanner = document.createElement("div");
          offlineBanner.className = "pwa-banner pwa-offline-banner";
          offlineBanner.setAttribute("role", "status");
          const text = document.createElement("span");
          text.className = "pwa-banner-text";
          text.textContent = "You are offline. Cached pages and local guest tasks remain available.";
          offlineBanner.appendChild(text);
          getPwaBannerHost().appendChild(offlineBanner);
        }
      } else if (offlineBanner) {
        offlineBanner.remove();
        offlineBanner = null;
      }
    }

    syncOfflineBanner();
    window.addEventListener("offline", syncOfflineBanner);
    window.addEventListener("online", syncOfflineBanner);
  }

  function setupServiceWorkerUpdates() {
    if (typeof window === "undefined" || !("serviceWorker" in navigator)) {
      return;
    }

    let shouldReloadOnControllerChange = false;
    let isReloading = false;
    let dismissedWorker = null;
    let activeBanner = null;
    let activeRegistration = null;
    let lastCheckAt = 0;

    function removeUpdateBanner() {
      if (activeBanner) {
        activeBanner.remove();
        activeBanner = null;
      }
    }

    function showUpdateBanner(waitingWorker) {
      if (!waitingWorker || waitingWorker === dismissedWorker) {
        return;
      }
      if (!navigator.serviceWorker.controller) {
        return;
      }

      removeUpdateBanner();

      const banner = document.createElement("div");
      banner.className = "pwa-banner pwa-update-banner";
      banner.setAttribute("role", "status");

      const text = document.createElement("span");
      text.className = "pwa-banner-text";
      text.textContent = "A new version of ToDoList is available.";

      const actions = document.createElement("div");
      actions.className = "pwa-banner-actions";

      const updateBtn = document.createElement("button");
      updateBtn.type = "button";
      updateBtn.className = "pwa-banner-btn pwa-update-btn";
      updateBtn.textContent = "Update";
      updateBtn.addEventListener("click", () => {
        shouldReloadOnControllerChange = true;
        updateBtn.disabled = true;
        updateBtn.textContent = "Updating...";
        const targetWorker = (activeRegistration && activeRegistration.waiting) || waitingWorker;
        if (!targetWorker || targetWorker.state === "redundant") {
          window.location.reload();
          return;
        }
        if (targetWorker.state === "activated") {
          window.location.reload();
          return;
        }
        targetWorker.postMessage({ type: "SKIP_WAITING" });
      });

      const dismissBtn = document.createElement("button");
      dismissBtn.type = "button";
      dismissBtn.className = "pwa-banner-btn pwa-dismiss-btn";
      dismissBtn.textContent = "Later";
      dismissBtn.setAttribute("aria-label", "Dismiss update notice");
      dismissBtn.addEventListener("click", () => {
        dismissedWorker = waitingWorker;
        removeUpdateBanner();
      });

      actions.append(updateBtn, dismissBtn);
      banner.append(text, actions);
      getPwaBannerHost().prepend(banner);
      activeBanner = banner;
    }

    function watchInstallingWorker(registration, worker) {
      if (!worker) {
        return;
      }
      worker.addEventListener("statechange", () => {
        if (worker.state === "installed" && navigator.serviceWorker.controller) {
          showUpdateBanner(registration.waiting || worker);
        }
      });
    }

    function checkForUpdates(force = false) {
      if (!activeRegistration || navigator.onLine === false) {
        return;
      }
      const now = Date.now();
      if (!force && now - lastCheckAt < 30_000) {
        return;
      }
      lastCheckAt = now;
      activeRegistration.update().catch(() => {
        // Ignore transient offline or server-unavailable update checks.
      });
    }

    navigator.serviceWorker.addEventListener("controllerchange", () => {
      if (!shouldReloadOnControllerChange || isReloading) {
        return;
      }
      isReloading = true;
      window.location.reload();
    });

    window.addEventListener("load", () => {
      navigator.serviceWorker
        .register("./sw.js", { updateViaCache: "none" })
        .then((registration) => {
          activeRegistration = registration;
          lastCheckAt = Date.now();

          if (registration.waiting && navigator.serviceWorker.controller) {
            showUpdateBanner(registration.waiting);
          }

          if (registration.installing) {
            watchInstallingWorker(registration, registration.installing);
          }

          registration.addEventListener("updatefound", () => {
            watchInstallingWorker(registration, registration.installing);
          });

          document.addEventListener("visibilitychange", () => {
            if (document.visibilityState === "visible") {
              checkForUpdates(false);
            }
          });
          window.addEventListener("online", () => checkForUpdates(true));
          window.setInterval(() => checkForUpdates(false), 30 * 60 * 1000);
        })
        .catch(() => {
          // Ignore registration errors on unsupported schemes.
        });
    });
  }

  function setupPwa() {
    setupNetworkBanner();
    setupServiceWorkerUpdates();

    const installBtn = document.querySelector(".install-btn");
    if (typeof window === "undefined" || !installBtn) {
      return;
    }

    let deferredInstallPrompt = null;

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

  function formatDate(isoString) {
    if (!isoString) {
      return "";
    }
    const date = new Date(isoString);
    if (Number.isNaN(date.getTime())) {
      return isoString;
    }
    return date.toLocaleString(undefined, {
      dateStyle: "medium",
      timeStyle: "short",
    });
  }

  window.ToDoApp = {
    apiRequest,
    setupMobileMenu,
    setupPwa,
    formatDate,
  };
})();
