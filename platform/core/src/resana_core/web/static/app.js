(() => {
  const toAscii = (value) => value.replace(/[۰-۹]/g, (d) => String("۰۱۲۳۴۵۶۷۸۹".indexOf(d))).replace(/[٠-٩]/g, (d) => String("٠١٢٣٤٥٦٧٨٩".indexOf(d)));

  document.querySelectorAll("[data-reveal]").forEach((button) => {
    const input = document.getElementById(button.dataset.reveal);
    if (!input) return;
    button.addEventListener("click", () => {
      const shown = input.type === "text";
      input.type = shown ? "password" : "text";
      button.textContent = shown ? button.dataset.show : button.dataset.hide;
    });
  });

  document.querySelectorAll("[data-code]").forEach((group) => {
    const target = document.getElementById(group.dataset.code);
    const boxes = Array.from(group.querySelectorAll("input"));
    const sync = () => {
      target.value = boxes.map((b) => b.value).join("");
      if (target.value.length === boxes.length && group.dataset.autosubmit !== undefined) {
        target.form.requestSubmit();
      }
    };
    boxes.forEach((box, index) => {
      box.addEventListener("input", () => {
        box.value = toAscii(box.value).replace(/\D/g, "").slice(-1);
        if (box.value && boxes[index + 1]) boxes[index + 1].focus();
        sync();
      });
      box.addEventListener("keydown", (event) => {
        if (event.key === "Backspace" && !box.value && boxes[index - 1]) boxes[index - 1].focus();
      });
      box.addEventListener("paste", (event) => {
        const text = toAscii((event.clipboardData || window.clipboardData).getData("text")).replace(/\D/g, "");
        if (!text) return;
        event.preventDefault();
        boxes.forEach((b, i) => { b.value = text[i] || ""; });
        (boxes[Math.min(text.length, boxes.length) - 1] || box).focus();
        sync();
      });
    });
    group.hidden = false;
    target.type = "hidden";
    if (boxes[0]) boxes[0].focus();
  });

  document.querySelectorAll("[data-copy]").forEach((button) => {
    button.addEventListener("click", async () => {
      const source = document.getElementById(button.dataset.copy);
      if (!source) return;
      try {
        await navigator.clipboard.writeText(source.value || source.textContent || "");
        const label = button.textContent;
        button.textContent = button.dataset.done || "✓";
        setTimeout(() => { button.textContent = label; }, 1600);
      } catch (error) {
        source.select();
      }
    });
  });

  document.querySelectorAll("form[data-confirm]").forEach((form) => {
    form.addEventListener("submit", (event) => {
      if (!window.confirm(form.dataset.confirm)) event.preventDefault();
    });
  });

  document.querySelectorAll("select[data-autosubmit]").forEach((select) => {
    select.addEventListener("change", () => select.form.requestSubmit());
  });

  document.querySelectorAll("input[type=file][data-filename]").forEach((input) => {
    const label = document.getElementById(input.dataset.filename);
    input.addEventListener("change", () => {
      if (label && input.files && input.files[0]) label.textContent = input.files[0].name;
    });
  });

  document.querySelectorAll("form").forEach((form) => {
    form.addEventListener("submit", () => {
      const button = form.querySelector("button[type=submit]:not([data-keep])");
      if (button) setTimeout(() => { button.disabled = true; }, 0);
    });
  });
})();
