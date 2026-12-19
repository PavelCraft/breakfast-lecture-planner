(() => {
  const scope = window.scheduleEditLockScope || "schedule";
  const randomId = () => Array.from(crypto.getRandomValues(new Uint8Array(12)),
    (byte) => byte.toString(16).padStart(2, "0")).join("");
  function getBrowserId() {
    if (!navigator.locks?.request) return null;
    try {
      const key = "schedule-edit-browser";
      if (!/^[a-f0-9]{24}$/.test(localStorage.getItem(key) || "")) {
        localStorage.setItem(key, randomId());
      }
      return localStorage.getItem(key);
    } catch { return null; }
  }
  const browserId = getBrowserId();
  const token = browserId ? `browser:${browserId}:${randomId()}` : randomId();
  let owner = null;
  let heartbeat = null;
  let releaseBrowserLock = null;
  let acquiring = false;
  const csrfToken = () => document.querySelector('[name="csrfmiddlewaretoken"]')?.value || "";

  const requestBody = (action) => new URLSearchParams({
    csrfmiddlewaretoken: csrfToken(), action, token, scope,
  });

  async function request(action) {
    const response = await fetch(window.scheduleEditLockUrl, {
      method: "POST", body: requestBody(action), headers: { "X-Requested-With": "XMLHttpRequest" },
    });
    const data = await response.json();
    if (!response.ok) {
      const error = new Error(data.error || "Не удалось изменить блокировку редактирования.");
      error.retryOwnLock = response.status === 409 && data.same_user;
      throw error;
    }
    return data;
  }

  async function acquireBrowserLock() {
    if (!browserId || releaseBrowserLock) return;
    await new Promise((resolve, reject) => {
      navigator.locks.request(`schedule-editor:${scope}`, { ifAvailable: true }, (lock) => {
        if (!lock) {
          reject(new Error("Расписание уже открыто для редактирования в другой вкладке этого браузера."));
          return;
        }
        return new Promise((release) => {
          releaseBrowserLock = release;
          resolve();
        });
      }).catch(reject);
    });
  }

  function freeBrowserLock() {
    releaseBrowserLock?.();
    releaseBrowserLock = null;
  }

  window.scheduleEditLock = {
    token,
    async acquire(nextOwner) {
      if (owner && owner !== nextOwner) throw new Error("Сначала сохраните изменения или выйдите из уже открытого режима редактирования.");
      if (acquiring) throw new Error("Редактор уже открывается.");
      acquiring = true;
      try {
        await acquireBrowserLock();
        try {
          await request("acquire");
        } catch (error) {
          if (!error.retryOwnLock) throw error;
          await new Promise((resolve) => window.setTimeout(resolve, 600));
          await request("acquire");
        }
        owner = nextOwner;
        window.clearInterval(heartbeat);
        heartbeat = window.setInterval(() => request("renew").catch(console.error), 25 * 1000);
      } catch (error) {
        freeBrowserLock();
        throw error;
      } finally {
        acquiring = false;
      }
    },
    async release(currentOwner) {
      if (owner && owner !== currentOwner) return;
      try { await request("release"); } finally {
        owner = null;
        window.clearInterval(heartbeat);
        heartbeat = null;
        freeBrowserLock();
      }
    },
  };

  window.notifyScheduleUpdated = (details = {}) => {
    const updatedAt = String(Date.now());
    window.dispatchEvent(new CustomEvent("schedule-data-updated", {
      detail: { updatedAt, ...details },
    }));
    localStorage.setItem("schedule-data-updated", updatedAt);
  };

  window.addEventListener("pagehide", (event) => {
    if (!owner) return;
    window.clearInterval(heartbeat);
    heartbeat = null;
    freeBrowserLock();
    if (!event.persisted) owner = null;
    const body = requestBody("release");
    try {
      if (navigator.sendBeacon?.(window.scheduleEditLockUrl, body)) return;
    } catch { /* Try a keepalive request if Beacon is unavailable. */ }
    fetch(window.scheduleEditLockUrl, { method: "POST", body, keepalive: true }).catch(console.error);
  });

  window.addEventListener("pageshow", (event) => {
    if (event.persisted && owner) window.scheduleEditLock.acquire(owner).catch(console.error);
  });
  document.addEventListener("visibilitychange", () => {
    if (owner && heartbeat !== null && document.visibilityState === "visible") {
      request("renew").catch(console.error);
    }
  });
})();
