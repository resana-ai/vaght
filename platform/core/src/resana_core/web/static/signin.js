(() => {
  const email = document.getElementById("email");
  const mirror = document.getElementById("code-email");
  if (!email || !mirror) return;
  const sync = () => { mirror.value = email.value; };
  email.addEventListener("input", sync);
  sync();
})();
