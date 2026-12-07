function kartikaRanges(results) {
  const ranges = [];
  results.forEach((result, index) => {
    if (!result.kartikaPeriod) return;
    const previous = ranges.at(-1);
    if (previous?.period === result.kartikaPeriod && previous.last === index - 1) {
      previous.last = index;
    } else {
      ranges.push({ period: result.kartikaPeriod, first: index, last: index });
    }
  });
  return ranges;
}

document.addEventListener("DOMContentLoaded", () => {
  document.querySelectorAll("[data-schedule-calendar]").forEach((calendar) => {
    const monthSelect = calendar.querySelector("[data-calendar-month]");
    const yearSelect = calendar.querySelector("[data-calendar-year]");
    const week = calendar.querySelector("[data-calendar-week]");
    const kartikaBars = calendar.querySelector("[data-calendar-kartika-bars]");
    const schedules = calendar.querySelector("[data-calendar-schedules]");
    const categories = Array.from(calendar.querySelectorAll("[data-calendar-category]"));
    const scheduleUrl = calendar.dataset.scheduleUrl;
    const editIconUrl = calendar.dataset.editIcon;
    const canEdit = calendar.dataset.canEdit === "true";
    const dailyEditorContainer = calendar.querySelector("[data-daily-schedule-editor]");
    const dailyScheduleForm = calendar.querySelector("[data-daily-schedule-form]");
    const dailyScheduleDate = calendar.querySelector("[data-daily-schedule-date]");
    const dailyScheduleError = calendar.querySelector("[data-daily-schedule-error]");
    const scheduleCache = new Map();

    const locale = calendar.dataset.locale || "en";
    const todayKey = calendar.dataset.today;
    const weekdayNames = calendar.dataset.weekdaysShort.split("|");
    const weekdayNamesLong = calendar.dataset.weekdaysLong.split("|");
    const emptyMessage = locale.startsWith("lt")
      ? "Šiai dienai programa dar nepaskelbta."
      : "The schedule for this day has not been published yet.";
    const categoryColors = {
      ekadashi: "#c92f35",
      fast: "#c98a24",
      holiday: "#3da44a",
      saints: "#2867b2",
    };
    const softCategoryColors = {
      ekadashi: "#f9dfdf",
      fast: "#f7ead3",
      holiday: "#e2f2e5",
      saints: "#dcefee",
    };
    const categoryNames = locale.startsWith("lt") ? {
      ekadashi: "Ekadašis", fast: "Pasninkas", holiday: "Šventė", saints: "Šventųjų dienos",
    } : {
      ekadashi: "Ekadashi", fast: "Fasting", holiday: "Holiday", saints: "Saints' days",
    };

    function categoryHalo(colors) {
      if (colors.length === 1) return colors[0];
      const step = 360 / colors.length;
      const blend = Math.min(8, step * 0.08);
      const stops = [`${colors[0]} 0deg`];
      colors.forEach((color, index) => {
        const boundary = (index + 1) * step;
        stops.push(`${color} ${boundary - blend}deg`);
        stops.push(`${colors[(index + 1) % colors.length]} ${Math.min(360, boundary + blend)}deg`);
      });
      return `conic-gradient(from -90deg, ${stops.join(", ")})`;
    }

    const todayParts = /^\d{4}-\d{2}-\d{2}$/.test(todayKey || "")
      ? todayKey.split("-").map(Number)
      : null;
    let selectedDate = todayParts
      ? new Date(todayParts[0], todayParts[1] - 1, todayParts[2], 12)
      : new Date();
    let editingCard = null;
    let weekVersion = 0;
    let renderVersion = 0;
    let cacheGeneration = 0;
    let lastRenderedDate = null;
    let navigationAnimations = [];
    let navigationOverlays = [];
    const kartikaRemovalTimers = new Map();
    selectedDate.setHours(12, 0, 0, 0);

    const copyDate = (date) => new Date(date.getFullYear(), date.getMonth(), date.getDate(), 12);
    const shiftedDate = (date, days) => {
      const shifted = copyDate(date);
      shifted.setDate(shifted.getDate() + days);
      return shifted;
    };
    const dateKey = (date) => [
      date.getFullYear(),
      String(date.getMonth() + 1).padStart(2, "0"),
      String(date.getDate()).padStart(2, "0"),
    ].join("-");

    const initialDateKey = new URL(window.location.href).searchParams.get("calendar_date");
    if (/^\d{4}-\d{2}-\d{2}$/.test(initialDateKey || "")) {
      const [year, month, day] = initialDateKey.split("-").map(Number);
      const requestedDate = new Date(year, month - 1, day, 12);
      if (dateKey(requestedDate) === initialDateKey) selectedDate = requestedDate;
    }

    function rememberSelectedDate() {
      const url = new URL(window.location.href);
      url.searchParams.set("calendar_date", dateKey(selectedDate));
      window.history.replaceState(window.history.state, "", url);
      document.querySelectorAll('.language-switcher form input[name="next"]').forEach(input => {
        input.value = url.pathname + url.search + url.hash;
      });
    }

    async function loadSchedule(date, forceRefresh = false) {
      const key = dateKey(date);
      if (!forceRefresh && scheduleCache.has(key)) return scheduleCache.get(key);
      const generation = cacheGeneration;
      try {
        const response = await fetch(`${scheduleUrl}?date=${encodeURIComponent(key)}`, {
          cache: "no-store",
          headers: { "X-Requested-With": "XMLHttpRequest" },
        });
        if (!response.ok) throw new Error("Не удалось загрузить расписание");
        const data = await response.json();
        if (generation === cacheGeneration) scheduleCache.set(key, data);
        return data;
      } catch (error) {
        console.error(error);
        return { date: key, content: "", exists: false, error: error.message };
      }
    }

    function createDateButton(date, index) {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "schedule-calendar__date";
      button.dataset.date = dateKey(date);
      button.setAttribute("aria-label", date.toLocaleDateString(locale, { dateStyle: "full" }));
      button.setAttribute("aria-pressed", String(dateKey(date) === dateKey(selectedDate)));
      const distance = Math.round((date - selectedDate) / 86400000);
      if (distance === 0) button.classList.add("is-selected");
      if (Math.abs(distance) === 1) button.classList.add("is-neighbour");
      button.innerHTML = `
        <span class="schedule-calendar__weekday">${weekdayNames[index % 7]}</span>
        <span class="schedule-calendar__date-number">${date.getDate()}</span>
        <span class="schedule-calendar__date-dots" aria-hidden="true"></span>
      `;
      if (dateKey(date) === todayKey) {
        button.classList.add("is-today");
      }
      button.addEventListener("click", () => {
        selectedDate = copyDate(date);
        render(true, true);
      });
      return button;
    }

    function renderWeek(animateKartika = false) {
      const version = ++weekVersion;
      week.replaceChildren();
      kartikaRemovalTimers.forEach((timer) => window.clearTimeout(timer));
      kartikaRemovalTimers.clear();
      kartikaBars.querySelectorAll(".is-removing").forEach((segment) => segment.remove());
      if (!animateKartika) {
        kartikaBars.replaceChildren();
        kartikaBars.hidden = true;
      }
      categories.forEach((category) => category.classList.remove("is-active"));
      const requests = [];
      for (let offset = -3; offset <= 3; offset += 1) {
        const date = shiftedDate(selectedDate, offset);
        const button = createDateButton(date, (date.getDay() + 6) % 7);
        week.append(button);
        requests.push(loadSchedule(date).then((data) => {
          if (!button.isConnected || version !== weekVersion) {
            return { kartikaPeriod: null, categories: [] };
          }
          const colors = (data.categories || []).map((kind) => categoryColors[kind]).filter(Boolean);
          if (colors.length) {
            button.classList.add("has-categories");
            button.style.setProperty("--date-halo", categoryHalo(colors));
            const dots = button.querySelector(".schedule-calendar__date-dots");
            colors.forEach((color) => {
              const dot = document.createElement("span");
              dot.className = "schedule-calendar__date-dot";
              dot.style.setProperty("--dot-color", color);
              dots.append(dot);
            });
          }
          return {
            kartikaPeriod: data.kartika ? data.kartika_period : null,
            categories: (data.categories || []).filter((kind) => categoryColors[kind]),
          };
        }));
      }
      Promise.all(requests).then((results) => {
        if (version !== weekVersion) return;
        const visible = window.matchMedia("(max-width: 800px)").matches
          ? results.slice(1, 6)
          : results;
        const visibleCategories = new Set(visible.flatMap((result) => result.categories));
        categories.forEach((category) => {
          category.classList.toggle(
            "is-active",
            visibleCategories.has(category.dataset.calendarCategory),
          );
        });
        const ranges = kartikaRanges(visible);
        const existing = new Map(Array.from(
          kartikaBars.querySelectorAll("[data-kartika-period]"),
          (segment) => [segment.dataset.kartikaPeriod, segment],
        ));
        if (ranges.length || existing.size) kartikaBars.hidden = false;
        ranges.forEach((range) => {
          let segment = existing.get(range.period);
          const isNew = !segment;
          if (isNew) {
            segment = document.createElement("div");
            segment.className = "schedule-calendar__kartika-segment";
            segment.dataset.kartikaPeriod = range.period;
            segment.innerHTML = "<span>KĀRTIKA</span>";
            segment.style.opacity = animateKartika ? "0" : "1";
            kartikaBars.append(segment);
          } else {
            existing.delete(range.period);
          }
          const left = `${((range.first + 0.5) / visible.length) * 100}%`;
          const right = `${((visible.length - range.last - 0.5) / visible.length) * 100}%`;
          if (isNew) {
            segment.style.left = left;
            segment.style.right = right;
            segment.getBoundingClientRect();
          }
          segment.classList.toggle("is-animated", animateKartika);
          segment.style.left = left;
          segment.style.right = right;
          segment.style.opacity = "1";
        });
        existing.forEach((segment) => {
          if (!animateKartika) {
            segment.remove();
            return;
          }
          segment.classList.add("is-animated", "is-removing");
          segment.style.opacity = "0";
          const timer = window.setTimeout(() => {
            segment.remove();
            kartikaRemovalTimers.delete(segment);
            if (version === weekVersion && !kartikaBars.children.length) {
              kartikaBars.hidden = true;
            }
          }, 1000);
          kartikaRemovalTimers.set(segment, timer);
        });
        if (!ranges.length && !animateKartika) kartikaBars.hidden = true;
      });
    }

    function ringSizes() {
      return new Map(Array.from(week.querySelectorAll(".schedule-calendar__date"), (button) => {
        const ring = button.querySelector(".schedule-calendar__date-number");
        const style = getComputedStyle(ring);
        return [button.dataset.date, {
          width: style.width,
          height: style.height,
          fontSize: style.fontSize,
          borderWidth: style.borderWidth,
        }];
      }));
    }

    function datePositions() {
      return new Map(Array.from(week.querySelectorAll(".schedule-calendar__date"), (button) => [
        button.dataset.date,
        { rect: button.getBoundingClientRect(), element: button.cloneNode(true) },
      ]));
    }

    function animateDatePositions(previousPositions, daysMoved) {
      if (!previousPositions) return;
      const buttons = Array.from(week.querySelectorAll(".schedule-calendar__date"));
      const visibleButtons = buttons.filter((button) => button.getBoundingClientRect().width > 0);
      const currentDates = new Set(visibleButtons.map((button) => button.dataset.date));
      const step = visibleButtons.length > 1
        ? visibleButtons[1].getBoundingClientRect().left - visibleButtons[0].getBoundingClientRect().left
        : 0;
      const shift = daysMoved * step;
      const options = { duration: 1000, easing: "cubic-bezier(.42, 0, .58, 1)" };

      buttons.forEach((button) => {
        const end = button.getBoundingClientRect();
        if (!end.width || !end.height) return;
        const previous = previousPositions.get(button.dataset.date);
        if (previous?.rect.width && previous.rect.height) {
          const x = previous.rect.left - end.left;
          const y = previous.rect.top - end.top;
          if (x || y) {
            navigationAnimations.push(button.animate([
              { transform: `translate(${x}px, ${y}px)` },
              { transform: "translate(0, 0)" },
            ], options));
          }
        } else {
          navigationAnimations.push(button.animate([
            { transform: `translateX(${shift}px)` },
            { transform: "translateX(0)" },
          ], options));
        }
      });

      const viewport = week.parentElement;
      const viewportRect = viewport.getBoundingClientRect();
      previousPositions.forEach(({ rect, element }, date) => {
        if (currentDates.has(date) || !rect.width || !rect.height) return;
        element.setAttribute("aria-hidden", "true");
        element.inert = true;
        Object.assign(element.style, {
          position: "absolute",
          left: `${rect.left - viewportRect.left}px`,
          top: `${rect.top - viewportRect.top}px`,
          width: `${rect.width}px`,
          height: `${rect.height}px`,
          margin: "0",
          pointerEvents: "none",
          zIndex: "2",
        });
        viewport.append(element);
        navigationOverlays.push(element);
        const animation = element.animate([
          { transform: "translateX(0)" },
          { transform: `translateX(${-shift}px)` },
        ], options);
        navigationAnimations.push(animation);
        animation.finished.then(() => element.remove(), () => element.remove());
      });
    }

    function animateDateRings(previousSizes) {
      if (!previousSizes) return;
      week.querySelectorAll(".schedule-calendar__date").forEach((button) => {
        const previous = previousSizes.get(button.dataset.date);
        if (!previous) return;
        const ring = button.querySelector(".schedule-calendar__date-number");
        const style = getComputedStyle(ring);
        const current = {
          width: style.width,
          height: style.height,
          fontSize: style.fontSize,
          borderWidth: style.borderWidth,
        };
        if (Object.keys(current).every((key) => current[key] === previous[key])) return;
        navigationAnimations.push(ring.animate([previous, current], {
          duration: 1000,
          easing: "cubic-bezier(.42, 0, .58, 1)",
        }));
      });
    }

    function hydrateScheduleCard(card, data) {
      const body = card.querySelector(".schedule-calendar__schedule-body");
      body.classList.remove("schedule-calendar__schedule-body--empty");
      body.innerHTML = data.exists && data.content.trim() ? data.content : "";
      if (!body.innerHTML && !data.archived) {
        body.textContent = data.error || emptyMessage;
        body.classList.add("schedule-calendar__schedule-body--empty");
      }
      const header = card.querySelector(".schedule-calendar__schedule-header");
      const priorLabels = header.querySelector(".schedule-calendar__event-labels");
      priorLabels?.remove();
      const kinds = (data.categories || []).filter((kind) => categoryColors[kind]);
      if (kinds.length === 1) {
        header.style.setProperty("--schedule-header-background", softCategoryColors[kinds[0]]);
      } else if (kinds.length > 1) {
        const stripe = 48;
        header.style.setProperty(
          "--schedule-header-background",
          `repeating-linear-gradient(135deg, ${kinds.map((kind, index) => `${softCategoryColors[kind]} ${index * stripe}px ${(index + 1) * stripe}px`).join(", ")})`
        );
      }
      if (kinds.length && calendar.dataset.showCategoryLabels === "true") {
        const labels = document.createElement("span");
        labels.className = "schedule-calendar__event-labels";
        kinds.forEach((kind) => {
          const label = document.createElement("span");
          label.className = "schedule-calendar__event-label";
          label.style.setProperty("--event-color", categoryColors[kind]);
          label.textContent = categoryNames[kind];
          labels.append(label);
        });
        header.append(labels);
      }
    }

    function fitScheduleCard(card) {
      if (!card?.isConnected || card.classList.contains("is-editing")) return;
      const content = card.querySelector(".schedule-calendar__schedule-content");
      const body = card.querySelector(".schedule-calendar__schedule-body");
      if (!body || !content || content.hidden) return;

      card.classList.remove("has-overflowing-schedule");
      body.classList.remove("is-compact", "is-dense", "is-overflowing");
      if (body.scrollHeight <= body.clientHeight + 1) return;
      body.classList.add("is-compact");
      if (body.scrollHeight <= body.clientHeight + 1) return;
      body.classList.add("is-dense");
      if (body.scrollHeight <= body.clientHeight + 1) return;
      body.classList.add("is-overflowing");
      card.classList.add("has-overflowing-schedule");
    }

    function waitForDailyEditor() {
      return new Promise((resolve) => {
        let attempts = 0;
        const findEditor = () => {
          const editor = window.editors?.["id_daily-content"];
          if (editor || attempts >= 40) {
            resolve(editor || null);
            return;
          }
          attempts += 1;
          window.setTimeout(findEditor, 50);
        };
        findEditor();
      });
    }

    async function closeDailyEditor() {
      if (!dailyEditorContainer) return;
      dailyEditorContainer.hidden = true;
      dailyScheduleError.hidden = true;
      if (editingCard?.isConnected) {
        editingCard.querySelector(".schedule-calendar__schedule-content").hidden = false;
        editingCard.classList.remove("is-editing");
        fitScheduleCard(editingCard);
      }
      schedules.after(dailyEditorContainer);
      editingCard = null;
      try {
        await window.scheduleEditLock?.release("daily-schedule");
      } catch (error) {
        console.error("Could not release schedule edit lock", error);
      }
    }

    async function openDailyEditor(card, date) {
      if (!dailyEditorContainer) return;
      try {
        await window.scheduleEditLock.acquire("daily-schedule");
      } catch (error) {
        alert(error.message);
        return;
      }
      const editor = await waitForDailyEditor();
      if (!editor || !card.isConnected) {
        console.error("CKEditor для дневного расписания не инициализирован");
        await window.scheduleEditLock.release("daily-schedule");
        return;
      }
      const data = await loadSchedule(date, true);
      if (data.error) {
        await window.scheduleEditLock.release("daily-schedule");
        alert(data.error);
        return;
      }
      const body = card.querySelector(".schedule-calendar__schedule-body");
      body.innerHTML = data.exists ? data.content : "";
      editor.setData(data.exists ? data.raw_content : "");
      dailyScheduleDate.value = dateKey(date);
      window.scheduleMarkerDailyContext = {
        kartikaStart: data.kartika_start,
        kartikaEnd: data.kartika_end,
      };
      dailyScheduleError.hidden = true;
      card.querySelector(".schedule-calendar__schedule-content").hidden = true;
      card.classList.add("is-editing");
      card.querySelector(".schedule-calendar__schedule-header").after(dailyEditorContainer);
      dailyEditorContainer.hidden = false;
      editingCard = card;
      editor.editing.view.focus();
    }

    function createScheduleCard(date, data) {
      const article = document.createElement("article");
      article.className = "schedule-calendar__schedule-card";
      article.dataset.date = dateKey(date);
      const editButton = canEdit && data.editable !== false
        ? `<button class="schedule-calendar__edit-button" type="button" data-daily-schedule-edit aria-label="Редактировать расписание" title="Редактировать"><img src="${editIconUrl}" alt=""></button>`
        : "";
      article.innerHTML = `
        <header class="schedule-calendar__schedule-header">
          <h3>${date.getDate()} d. ${weekdayNamesLong[date.getDay()]}</h3>
          ${editButton}
        </header>
        <div class="schedule-calendar__schedule-content">
          <div class="schedule-calendar__schedule-body"></div>
        </div>
      `;
      article.querySelector("[data-daily-schedule-edit]")?.addEventListener("click", () => {
        openDailyEditor(article, date);
      });
      hydrateScheduleCard(article, data);
      return article;
    }

    function renderSchedules(data) {
      if (editingCard) closeDailyEditor();
      const selectedCard = createScheduleCard(selectedDate, data);
      schedules.replaceChildren(selectedCard);
      fitScheduleCard(selectedCard);
    }

    function slideReplacement(container, incoming, outgoing, distance) {
      if (!incoming || !outgoing) return;
      outgoing.setAttribute("aria-hidden", "true");
      outgoing.inert = true;
      Object.assign(outgoing.style, {
        position: "absolute",
        left: `${incoming.offsetLeft}px`,
        top: `${incoming.offsetTop}px`,
        width: `${incoming.offsetWidth}px`,
        height: `${incoming.offsetHeight}px`,
        margin: "0",
        pointerEvents: "none",
        zIndex: "2",
      });
      container.append(outgoing);
      navigationOverlays.push(outgoing);
      const options = { duration: 1000, easing: "cubic-bezier(.42, 0, .58, 1)" };
      navigationAnimations.push(incoming.animate([
        { transform: `translateX(${distance}px)`, opacity: 0.8 },
        { transform: "translateX(0)", opacity: 1 },
      ], options));
      const outgoingAnimation = outgoing.animate([
        { transform: "translateX(0)", opacity: 1 },
        { transform: `translateX(${-distance}px)`, opacity: 0 },
      ], options);
      navigationAnimations.push(outgoingAnimation);
      outgoingAnimation.finished.then(() => outgoing.remove(), () => outgoing.remove());
    }

    function fadeScheduleCard(incoming, outgoing, geometry) {
      const oldHeight = geometry.height;
      const newHeight = incoming.getBoundingClientRect().height;
      schedules.style.height = `${oldHeight}px`;
      outgoing.setAttribute("aria-hidden", "true");
      outgoing.inert = true;
      Object.assign(outgoing.style, {
        position: "absolute",
        left: `${geometry.left}px`,
        top: `${geometry.top}px`,
        width: `${geometry.width}px`,
        height: `${oldHeight}px`,
        margin: "0",
        pointerEvents: "none",
        zIndex: "2",
      });
      schedules.append(outgoing);
      navigationOverlays.push(outgoing);
      const options = { duration: 1000, easing: "ease-in-out" };
      navigationAnimations.push(incoming.animate([{ opacity: 0 }, { opacity: 1 }], options));
      const outgoingAnimation = outgoing.animate([{ opacity: 1 }, { opacity: 0 }], options);
      navigationAnimations.push(outgoingAnimation);
      outgoingAnimation.finished.then(() => outgoing.remove(), () => outgoing.remove());
      const heightAnimation = schedules.animate(
        [{ height: `${oldHeight}px` }, { height: `${newHeight}px` }],
        { duration: 1000, easing: "cubic-bezier(.42, 0, .58, 1)" }
      );
      navigationAnimations.push(heightAnimation);
      heightAnimation.finished.then(
        () => { schedules.style.height = ""; },
        () => { schedules.style.height = ""; }
      );
    }

    function render(updateAddress = false, animateRings = false) {
      const version = ++renderVersion;
      const previousRingSizes = animateRings ? ringSizes() : null;
      const previousDatePositions = animateRings ? datePositions() : null;
      const daysMoved = lastRenderedDate
        ? Math.round((selectedDate - lastRenderedDate) / 86400000)
        : 0;
      const animateNavigation = daysMoved && updateAddress &&
        !window.matchMedia("(prefers-reduced-motion: reduce)").matches && !editingCard;
      navigationAnimations.forEach((animation) => animation.cancel());
      navigationOverlays.forEach((overlay) => overlay.remove());
      navigationAnimations = [];
      navigationOverlays = [];
      schedules.style.height = "";
      // Day navigation morphs the circles in the new week; keeping the old
      // week as an overlay would show a second, fading copy of each circle.
      const outgoingWeek = animateNavigation && !animateRings ? week.cloneNode(true) : null;
      lastRenderedDate = copyDate(selectedDate);
      if (updateAddress) rememberSelectedDate();
      monthSelect.value = String(selectedDate.getMonth());
      if (!Array.from(yearSelect.options).some((option) => Number(option.value) === selectedDate.getFullYear())) {
        yearSelect.add(new Option(String(selectedDate.getFullYear()), String(selectedDate.getFullYear())));
      }
      yearSelect.value = String(selectedDate.getFullYear());
      loadSchedule(selectedDate).then((data) => {
        if (version !== renderVersion || dateKey(selectedDate) !== data.date) return;
        const currentCard = animateNavigation
          ? schedules.querySelector(".schedule-calendar__schedule-card")
          : null;
        const outgoingCard = currentCard?.cloneNode(true);
        const outgoingGeometry = currentCard ? {
          left: currentCard.offsetLeft,
          top: currentCard.offsetTop,
          width: currentCard.getBoundingClientRect().width,
          height: currentCard.getBoundingClientRect().height,
        } : null;
        renderWeek(animateNavigation);
        if (animateNavigation && animateRings) {
          animateDatePositions(previousDatePositions, daysMoved);
          animateDateRings(previousRingSizes);
        }
        renderSchedules(data);
        if (animateNavigation) {
          if (outgoingWeek) {
            const direction = Math.sign(daysMoved);
            const weekDistance = direction * Math.min(Math.abs(daysMoved), 7) * week.clientWidth / 7;
            slideReplacement(week.parentElement, week, outgoingWeek, weekDistance);
          }
          const card = schedules.querySelector(".schedule-calendar__schedule-card");
          if (outgoingCard && outgoingGeometry) {
            fadeScheduleCard(card, outgoingCard, outgoingGeometry);
          }
        }
      });
    }

    function changeDate(days, animateRings = false) {
      selectedDate = shiftedDate(selectedDate, days);
      render(true, animateRings);
    }

    dailyScheduleForm?.addEventListener("submit", async (event) => {
      event.preventDefault();
      const submitButton = dailyScheduleForm.querySelector('[type="submit"]');
      submitButton.disabled = true;
      dailyScheduleError.hidden = true;
      try {
        const formData = new FormData(dailyScheduleForm);
        formData.append("edit_lock_token", window.scheduleEditLock.token);
        const response = await fetch(scheduleUrl, {
          method: "POST",
          body: formData,
          headers: { "X-Requested-With": "XMLHttpRequest" },
        });
        const data = await response.json();
        if (!response.ok) throw new Error(data.error || "Не удалось сохранить расписание");
        scheduleCache.set(data.date, { ...data, exists: true });
        if (editingCard?.isConnected) {
          const body = editingCard.querySelector(".schedule-calendar__schedule-body");
          body.classList.remove("schedule-calendar__schedule-body--empty");
          body.innerHTML = data.content;
        }
        await closeDailyEditor();
        window.notifyScheduleUpdated({ mainContent: data.main_content });
      } catch (error) {
        dailyScheduleError.textContent = error.message;
        dailyScheduleError.hidden = false;
      } finally {
        submitButton.disabled = false;
      }
    });
    calendar.querySelector("[data-daily-schedule-cancel]")?.addEventListener("click", closeDailyEditor);
    calendar.querySelector("[data-calendar-week-previous]").addEventListener("click", () => changeDate(-7));
    calendar.querySelector("[data-calendar-week-next]").addEventListener("click", () => changeDate(7));
    calendar.querySelector("[data-calendar-day-previous]").addEventListener("click", () => changeDate(-1, true));
    calendar.querySelector("[data-calendar-day-next]").addEventListener("click", () => changeDate(1, true));
    monthSelect.addEventListener("change", () => {
      selectedDate = new Date(selectedDate.getFullYear(), Number(monthSelect.value), 1, 12);
      render(true);
    });
    yearSelect.addEventListener("change", () => {
      const year = Number(yearSelect.value);
      const day = Math.min(selectedDate.getDate(), new Date(year, selectedDate.getMonth() + 1, 0).getDate());
      selectedDate = new Date(year, selectedDate.getMonth(), day, 12);
      render(true);
    });

    let swipeStartX = null;
    week.addEventListener("touchstart", (event) => {
      swipeStartX = event.changedTouches[0].screenX;
    }, { passive: true });
    week.addEventListener("touchend", (event) => {
      if (swipeStartX === null) return;
      const movement = event.changedTouches[0].screenX - swipeStartX;
      swipeStartX = null;
      if (Math.abs(movement) > 45) changeDate(movement < 0 ? 1 : -1, true);
    }, { passive: true });

    let scheduleSwipe = null;
    schedules.addEventListener("touchstart", (event) => {
      if (editingCard || event.touches.length !== 1 || event.target.closest("button, a, input, textarea, select")) {
        scheduleSwipe = null;
        return;
      }
      const touch = event.touches[0];
      scheduleSwipe = { x: touch.clientX, y: touch.clientY };
    }, { passive: true });
    schedules.addEventListener("touchend", (event) => {
      if (!scheduleSwipe || event.changedTouches.length !== 1) return;
      const touch = event.changedTouches[0];
      const movementX = touch.clientX - scheduleSwipe.x;
      const movementY = touch.clientY - scheduleSwipe.y;
      scheduleSwipe = null;
      if (Math.abs(movementX) < 50 || Math.abs(movementX) <= Math.abs(movementY) * 1.25) return;
      changeDate(movementX < 0 ? 1 : -1, true);
    }, { passive: true });
    schedules.addEventListener("touchcancel", () => {
      scheduleSwipe = null;
    }, { passive: true });

    const refreshScheduleData = () => {
      cacheGeneration += 1;
      scheduleCache.clear();
      render();
    };
    window.addEventListener("schedule-data-updated", refreshScheduleData);
    window.addEventListener("storage", (event) => {
      if (event.key === "schedule-data-updated") refreshScheduleData();
    });
    window.matchMedia("(max-width: 800px)").addEventListener("change", renderWeek);

    let fitAfterResize = null;
    window.addEventListener("resize", () => {
      window.clearTimeout(fitAfterResize);
      fitAfterResize = window.setTimeout(() => {
        fitScheduleCard(schedules.querySelector(".schedule-calendar__schedule-card"));
      }, 120);
    });

    render();
  });
});
