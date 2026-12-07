document.getElementById("append-schedule-week")?.addEventListener("click", () => {
  const editor = window.editors?.id_content;
  const dates = window.scheduleMarkerMainContext?.dayDates;
  if (!editor) return;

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
  const previousMonday = new Date(+previousSunday - 6 * dayMs);
  const doc = new DOMParser().parseFromString(editor.getData(), "text/html");
  const blocks = [...doc.body.children];
  const boundary = blocks.findLastIndex((node) =>
    /^savait[ėe]\s*[-–—№#]/i.test(node.textContent.trim()));
  const lastWeek = blocks.slice(boundary + 1).filter((node) => node.tagName === "H6");
  if (previousSunday.getUTCDay() !== 0 || boundary < 0 ||
      Number(blocks[boundary].textContent.trim().match(/\d+$/)?.[0]) !== isoWeek(previousMonday) ||
      lastWeek.length !== 7 || lastWeek.some((node, index) =>
        node.textContent.trim() !== heading(new Date(+previousMonday + index * dayMs), index))) {
    alert("Не удалось определить последнюю полную неделю. Проверьте заголовки и сохраните исправленное расписание, затем откройте редактор снова.");
    return;
  }

  const nextDates = weekdays.map((_, index) => new Date(+previousSunday + (index + 1) * dayMs));
  const monday = nextDates[0];
  const sunday = nextDates[6];
  const label = (date) => `${months[date.getUTCMonth()]} ${date.getUTCDate()} d.`;
  const lastBlock = blocks.filter((node) => node.textContent.trim() || node.tagName === "HR").at(-1);
  const separator = lastBlock?.tagName === "HR" ? "" : "<hr>";
  const html = separator + `<h2>savaitė — ${isoWeek(monday)}</h2>` +
    `<h4>${label(monday)} — ${label(sunday)}</h4>` +
    nextDates.map((date, index) => `<h6>${heading(date, index)}</h6><ul><li>derinama</li></ul>`).join("");
  const fragment = editor.data.toModel(editor.data.processor.toView(html));
  editor.model.change((writer) => {
    const root = editor.model.document.getRoot();
    const position = writer.createPositionAt(root, "end");
    const inserted = editor.model.insertContent(fragment, position);
    writer.setSelection(inserted.start);
  });
  dates.push(...nextDates.map((date) => date.toISOString().slice(0, 10)));
  editor.editing.view.focus();
});
