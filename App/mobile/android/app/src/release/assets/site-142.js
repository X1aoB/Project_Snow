;(() => {
  // #142 owns chat visits, audio, notifications and its business-layer guards.
  if (window !== top || location.origin !== "https://snow.xiaob.dev" ||
      !["/", "/index.html"].includes(location.pathname) ||
      import.meta.url !== location.origin + "/app.178ff6c66ed461f7.js" ||
      !window.SnowNative?.postMessage || typeof featureOn !== "function") return;

  // Only a consumed Android chat back that completed at #list reaches this
  // hook. A list button, a menu or a gathering confirmation never does.
  window.addEventListener("snow:phone-returned-to-list", () => {
    if (location.hash === "#list" && $("chat-app").dataset.view === "list" &&
        !document.querySelector("dialog[open],.menu") && !gatheringOpen()) go("home", "", {replace:true});
  });
  const input = document.getElementById("message-input");
  if (input) {
    const shortPrompt = () => {
      if (PHONE.matches && /^给.+发消息……$/.test(input.placeholder)) input.placeholder = "发点什么";
    };
    new MutationObserver(shortPrompt).observe(input,{attributes:true,attributeFilter:["placeholder"]});
    shortPrompt();
  }
})();
