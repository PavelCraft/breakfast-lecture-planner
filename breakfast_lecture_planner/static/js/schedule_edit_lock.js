(() => {
  const token = crypto.randomUUID ? crypto.randomUUID() : `${Date.now()}-${Math.random()}`;
  const scope = window.scheduleEditLockScope || "schedule";
  let owner = null;
  let heartbeat = null;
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

  window.scheduleEditLock = {
    token,
    async acquire(nextOwner) {
      if (owner && owner !== nextOwner) throw new Error("Сначала сохраните изменения или выйдите из уже открытого режима редактирования.");
      try {
        await request("acquire");
      } catch (error) {
        if (!error.retryOwnLock) throw error;
        // The closing tab's release may still be in flight.
        await new Promise((resolve) => window.setTimeout(resolve, 600));
        await request("acquire");
      }
      owner = nextOwner;
      window.clearInterval(heartbeat);
      heartbeat = window.setInterval(() => request("renew").catch(console.error), 25 * 1000);
    },
    async release(currentOwner) {
      if (owner && owner !== currentOwner) return;
      try { await request("release"); } finally {
        owner = null;
        window.clearInterval(heartbeat);
        heartbeat = null;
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
