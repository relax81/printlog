const $ = (id) => document.getElementById(id);
(async () => {
  $("u").value = (await chrome.storage.sync.get("printlogUrl")).printlogUrl || "";
  $("k").value = (await chrome.storage.local.get("apiKey")).apiKey || "";
})();
$("s").addEventListener("click", async () => {
  await chrome.storage.sync.set({ printlogUrl: $("u").value.trim() });
  await chrome.storage.local.set({ apiKey: $("k").value.trim() });
  $("m").textContent = "Saved.";
});
