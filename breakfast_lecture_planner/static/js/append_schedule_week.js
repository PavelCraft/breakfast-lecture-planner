document.getElementById("append-schedule-week")?.addEventListener("click", async ({ currentTarget: button }) => {
  const editor = window.editors?.id_content;
  if (!editor) return;
  const form = button.form;
  const draft = editor.getData();
  const token = window.scheduleEditLock.token;
  const body = new FormData(form);
  body.set("content", draft);
  body.set("action", "validate-schedule-draft");
  body.set("edit_lock_token", token);
  let dates;
  button.disabled = true;
  try {
    const response = await fetch(form.action, {
      method: "POST",
      body,
      headers: { "X-Requested-With": "XMLHttpRequest" },
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || "Не удалось проверить расписание.");
    dates = result.day_dates;
  } catch (error) {
    if (!form.closest("[hidden]")) alert(error.message);
    return;
  } finally {
    button.disabled = false;
  }
  if (form.closest("[hidden]") || window.scheduleEditLock.token !== token) return;
  if (editor.getData() !== draft) {
    alert("Текст изменился во время проверки. Нажмите кнопку ещё раз.");
    return;
  }

  const weekdays = ["Pirmadienis", "Antradienis", "Trečiadienis", "Ketvirtadienis",
    "Penktadienis", "Šeštadienis", "Sekmadienis"];
  const months = ["sausio", "vasario", "kovo", "balandžio", "gegužės", "birželio",
    "liepos", "rugpjūčio", "rugsėjo", "spalio", "lapkričio", "gruodžio"];
  const dayMs = 86400000;
  const isoWeek = (monday) => {
    const thursday = new Date(+monday + 3 * dayMs);
    return Math.ceil(((thursday - Date.UTC(thursday.getUTCFullYear(), 0, 1)) / dayMs + 1) / 7);
  };
  const heading = (date, index) => `${date.getUTCDate()} d. ${weekdays[index]}`;
  const previousSunday = new Date(dates?.at(-1) || NaN);
  const doc = new DOMParser().parseFromString(draft, "text/html");
  const blocks = [...doc.body.children];
  if (previousSunday.getUTCDay() !== 0) {
    alert("Последняя неделя должна заканчиваться воскресеньем.");
    return;
  }

  const nextDates = weekdays.map((_, index) => new Date(+previousSunday + (index + 1) * dayMs));
  const monday = nextDates[0];
  const sunday = nextDates[6];
  const label = (date) => `${months[date.getUTCMonth()]} ${date.getUTCDate()} d.`;
  const lastBlock = blocks.filter((node) => node.textContent.trim() || node.tagName === "HR").at(-1);
  const separator = lastBlock?.tagName === "HR" ? "" : "<hr>";
  const reading = "7:50 — „Šrimad-Bhagavatam“";
  const breakfast = "pusryčiai — Jugapryja matadži";
  const programme = [
    ["7:50 — Jo Dieviškoji Kilnybė A.Č. Bhaktivedanta Svamis Šrila Prabhupada", "pusryčiai — Vrindavan bihari prabhu"],
    [reading, breakfast, "18:30 — „Bhagavad-gitos“ skaitiniai Šatakula prabhu"],
    [reading, "pusryčiai — derinama", "17:00 — Kirtanų vakaras"],
    [reading, breakfast, "18:30 — „Bhakta programa“ Šatakula prabhu"],
    [reading, "* registracija šeštadienio pietums vyksta nuo sekmadienio 04:00 iki penktadienio 22:00", "pusryčiai — derinama"],
    [reading, "pusryčiai — Ravi Locena prabhu", "pietūs — derinama"],
    [reading, breakfast, "11.00 – Sekmadieninė svečių programa Paskaita – derinama",
      "Sekmadieniniai pietūs — derinama", "15:00 — Harinama"],
  ];
  const html = separator + `<h2>savaitė — ${isoWeek(monday)}</h2>` +
    `<h4>${label(monday)} — ${label(sunday)}</h4>` +
    nextDates.map((date, index) => `<h6>${heading(date, index)}</h6><ul>` +
      programme[index].map((line) => `<li>${line}</li>`).join("") + "</ul>").join("");
  const fragment = editor.data.toModel(editor.data.processor.toView(html));
  editor.model.change((writer) => {
    const root = editor.model.document.getRoot();
    const position = writer.createPositionAt(root, "end");
    const inserted = editor.model.insertContent(fragment, position);
    writer.setSelection(inserted.start);
  });
  if (window.scheduleMarkerMainContext) {
    window.scheduleMarkerMainContext.dayDates = [...dates, ...nextDates.map((date) => date.toISOString().slice(0, 10))];
  }
  editor.editing.view.focus();
});
