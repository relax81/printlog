// Adds print buttons (2 × 2 grid) to PartsBox's "ID Anything" window (next to "Print label").
(() => {
  const ID = /^[0-9a-z]{26}$/;
  // [size key used by printlog, button text, tooltip]
  const SIZES = [["s", "B1 30 × 20", ""], ["l", "B1 40 × 30", ""],
    ["q", "QR 24 × 24", "QR code only (or with a short text), 24 × 24 mm"], ["m", "57 × 32", ""]];

  // PartsBox shows the ID in several pieces (the short ID is bold) next to other text such as the "Copy ID" buttons,
  // so join consecutive lowercase/digit text nodes until they make 26 characters
  function findId(root) {
    const w = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    let buf = "";
    for (let n = w.nextNode(); n; n = w.nextNode()) {
      const s = n.nodeValue.trim();
      if (!s) continue;
      if (!/^[0-9a-z]+$/.test(s)) { buf = ""; continue; }
      buf += s;
      if (buf.length === 26) return buf;
      if (buf.length > 26) buf = s;
    }
    return "";
  }

  // the smallest element that holds the "ID Anything" title, the ID and the "Print label" button
  // (any element type: PartsBox may render the button as a div or span)
  function windows() {
    const out = [];
    for (const el of document.querySelectorAll("body *")) {
      if (el.children.length > 3 || !/^\s*print\s+label\s*$/i.test(el.textContent || "")) continue;
      if ([...el.children].some((c) => /^\s*print\s+label\s*$/i.test(c.textContent || "") && c.tagName !== "SVG" && c.tagName !== "I")) continue; // innermost only
      let p = el;
      for (let i = 0; i < 10 && p.parentElement; i++) {
        p = p.parentElement;
        if (/ID Anything/i.test(p.textContent || "") && findId(p)) { out.push([el, p]); break; }
      }
    }
    return out;
  }

  function inject() {
    for (const [btn, win] of windows()) {
      if (win.querySelector("[data-printlog]")) continue;
      const bar = document.createElement("div");
      bar.dataset.printlog = "1";
      bar.style.cssText = "display:grid;grid-template-columns:1fr 1fr;gap:8px;margin:8px 0";
      for (const [size, label, tip] of SIZES) {
        const b = document.createElement("button");
        b.type = "button";
        b.textContent = "🖨 " + label;
        b.title = tip || "printlog";
        b.style.cssText = "white-space:nowrap;padding:6px 12px;border:1px solid #888;border-radius:4px;background:#fff;cursor:pointer;font:inherit";
        b.addEventListener("click", (ev) => {
          ev.preventDefault();
          ev.stopPropagation();
          chrome.runtime.sendMessage({ type: "label", id: findId(win), size });
        });
        bar.appendChild(b);
      }
      const host = btn.closest("button, a, [role=button]") || btn;
      host.parentElement.insertAdjacentElement("afterend", bar);
    }
  }

  let t = 0;
  new MutationObserver(() => { clearTimeout(t); t = setTimeout(inject, 150); })
    .observe(document.body, { childList: true, subtree: true });
  inject();
  console.log("[printlog] PartsBox label buttons active");
})();
