// Lists the visible form fields of a page. It reads only, apart from numbering the fields it finds.
() => {
  const text = (n) => (n ? (n.innerText || n.textContent || "") : "").replace(/\s+/g, " ").trim();
  const shown = (el) => {
    const r = el.getBoundingClientRect(), s = getComputedStyle(el);
    return r.width > 0 && r.height > 0 && s.visibility !== "hidden" && s.display !== "none";
  };
  const labelOf = (el) => {
    const ids = (el.getAttribute("aria-labelledby") || "").split(/\s+/).filter(Boolean);
    const byId = ids.map((i) => text(document.getElementById(i))).join(" ").trim();
    if (byId) return byId;
    if (el.getAttribute("aria-label")) return el.getAttribute("aria-label");
    if (el.labels && el.labels.length) {
      const c = el.labels[0].cloneNode(true);
      c.querySelectorAll("input,select,textarea,option").forEach((x) => x.remove());
      if (text(c)) return text(c);
    }
    for (let n = el.parentElement, i = 0; n && i < 4; n = n.parentElement, i++) {
      const others = n.querySelectorAll("input:not([type=hidden]),select,textarea");
      if (el.type !== "radio" && el.type !== "checkbox" && [...others].some((o) => o !== el && shown(o))) break;
      const l = n.querySelector("label,legend,[class*=label i]");
      if (l && text(l)) return text(l);
    }
    return "";
  };
  const groupOf = (el) => {
    const f = el.closest("fieldset,[role=radiogroup],[role=group]");
    if (!f) return "";
    const ids = (f.getAttribute("aria-labelledby") || "").split(/\s+/).filter(Boolean);
    return ids.map((i) => text(document.getElementById(i))).join(" ").trim() || f.getAttribute("aria-label") || text(f.querySelector("legend"));
  };
  let n = window.__jaCount || 0;
  const out = [];
  for (const el of document.querySelectorAll("input,select,textarea")) {
    const type = el.tagName === "SELECT" ? "select" : el.tagName === "TEXTAREA" ? "textarea" : (el.type || "text").toLowerCase();
    if (["hidden", "submit", "button", "image", "reset"].includes(type) || el.disabled || el.readOnly) continue;
    // Styled file pickers and choice buttons often hide the real input behind a visible label
    const parent = el.closest("label") || el.parentElement;
    if (!shown(el) && !(["file", "radio", "checkbox"].includes(type) && parent && shown(parent))) continue;
    if (!el.dataset.jaId) el.dataset.jaId = String(++n);
    out.push({
      ja: el.dataset.jaId, type, label: labelOf(el), group: groupOf(el), name: el.name || "", id: el.id || "",
      autocomplete: el.getAttribute("autocomplete") || "", placeholder: el.placeholder || "",
      required: el.required || el.getAttribute("aria-required") === "true" || /[*✱]\s*$/.test(labelOf(el)),
      combobox: el.getAttribute("role") === "combobox",
      options: type === "select" ? [...el.options].map((o) => o.text.trim()) : [],
      filled: type === "file" ? el.files.length > 0 : ["radio", "checkbox"].includes(type) ? el.checked : type === "select" ? el.selectedIndex > 0 : !!el.value,
    });
  }
  window.__jaCount = n;
  return out;
}
