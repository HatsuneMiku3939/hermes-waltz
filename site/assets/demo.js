// Editorial showcase: Interactive Workbench, Use-Case Filter, and Copy

document.addEventListener("DOMContentLoaded", () => {
  // 1. Copy buttons
  const CHECK_ICON = `<svg class="icon icon--sm" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m5 12 5 5 9-9"/></svg>`;
  document.querySelectorAll(".copy-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const targetId = btn.getAttribute("data-copy-target");
      const transcript = btn.closest(".transcript");
      const el = targetId
        ? document.getElementById(targetId)
        : transcript
          ? transcript.querySelector("[data-copy-source]")
          : btn.parentElement?.querySelector("pre");
      if (!el) return;
      const text = el.textContent || "";
      const origHtml = btn.innerHTML;
      try {
        await navigator.clipboard.writeText(text);
        btn.innerHTML = `${CHECK_ICON}<span class="copy-label">Copied</span>`;
        setTimeout(() => { btn.innerHTML = origHtml; }, 1600);
      } catch {
        const label = btn.querySelector(".copy-label");
        if (label) label.textContent = "Copy failed";
        setTimeout(() => { btn.innerHTML = origHtml; }, 1600);
      }
    });
  });

  // 3. Home Interactive Workbench
  const workbench = document.getElementById("interactive-demo");
  if (workbench) {
    const scenarios = {
      fyi: {
        mailFrom: "From: newsletter@example-shop.com",
        mailSubject: "[Weekly Newsletter] December deals and shipping schedule",
        mailBody: "Browse our seasonal picks and holiday delivery cutoffs. No reply needed.",
        traceMode: "full",
        traceRule: "fyi-trash-quickstart",
        traceNotify: "false",
        traceDecision: "TRIAGED_SILENT",
        traceReason: "Promotional FYI mail with no action needed. Moves to Trash under your rule and keeps chat silent.",
        outcomeStatus: "Moved to Trash, 0 chat notifications",
        outcomeClass: "outcome-status outcome-status--quiet",
        outcomeHtml: `
          <p class="outcome-line">Hermes Gmail connector moved the thread to Trash.</p>
          <p class="outcome-line">Bound Discord and Telegram channels received zero messages.</p>
        `,
      },
      auto_action: {
        mailFrom: "From: reservations@smile-dental.example",
        mailSubject: "[Confirmed] Dental checkup on Mon, Dec 28 at 14:00",
        mailBody: "Your dental checkup is confirmed for Dec 28 at 14:00. Location: Smile Dental Downtown.",
        traceMode: "full + auto_actions",
        traceRule: "confirmed-booking-to-private-cal",
        traceNotify: "true",
        traceDecision: "DELIVERED",
        traceReason: "Confirmed booking with date, start time, and location. Checks Google Calendar for duplicates, infers 1h end time, creates a private event.",
        outcomeStatus: "Private calendar event created",
        outcomeClass: "outcome-status",
        outcomeHtml: `
          <p class="outcome-line">Created private event: <code>Mon, Dec 28 14:00-15:00</code> at Smile Dental Downtown (no duplicate found).</p>
          <p class="outcome-quote"><strong>Hermes in #personal:</strong> Added your confirmed dental checkup (Dec 28, 14:00-15:00) to your private calendar.</p>
        `,
      },
    };

    const renderScenario = (key) => {
      const s = scenarios[key];
      if (!s) return;
      workbench.querySelectorAll(".seg-tab").forEach((t) => {
        t.setAttribute("aria-selected", t.getAttribute("data-scenario") === key ? "true" : "false");
      });
      document.getElementById("demo-mail-from").textContent = s.mailFrom;
      document.getElementById("demo-mail-subject").textContent = s.mailSubject;
      document.getElementById("demo-mail-body").textContent = s.mailBody;
      document.getElementById("demo-trace-mode").textContent = s.traceMode;
      document.getElementById("demo-trace-rule").textContent = s.traceRule;
      document.getElementById("demo-trace-notify").textContent = s.traceNotify;
      document.getElementById("demo-trace-decision").textContent = s.traceDecision;
      document.getElementById("demo-trace-reason").textContent = s.traceReason;
      const statusEl = document.getElementById("demo-outcome-status");
      statusEl.textContent = s.outcomeStatus;
      statusEl.className = s.outcomeClass;
      document.getElementById("demo-outcome-detail").innerHTML = s.outcomeHtml;
    };

    workbench.querySelectorAll(".seg-tab").forEach((btn) => {
      btn.addEventListener("click", () => renderScenario(btn.getAttribute("data-scenario")));
    });
    renderScenario("fyi");
  }

  // 3b. Home Visual Showcase Tabs (In your chat / Webapp trace)
  const showcase = document.getElementById("visual-showcase");
  if (showcase) {
    const meta = {
      chat: {
        badge: "Sample Discord thread",
        caption: "Synthetic example based on daily Discord use: calendar reminders cross-checked with mail, security alerts, automatic task creation, and one-line follow-up cleanup.",
      },
      trace: {
        badge: "Webapp sidebar",
        caption: "Run Trace Inspector in the Hermes Webapp sidebar showing a promotional email moved to Trash with zero notifications.",
      },
    };
    const badgeEl = document.getElementById("shot-badge");
    const captionEl = document.getElementById("shot-caption");
    const selectShot = (key) => {
      showcase.querySelectorAll("[data-shot-tab]").forEach((btn) => {
        btn.setAttribute("aria-selected", btn.getAttribute("data-shot-tab") === key ? "true" : "false");
      });
      showcase.querySelectorAll("[data-shot-panel]").forEach((panel) => {
        panel.hidden = panel.getAttribute("data-shot-panel") !== key;
      });
      showcase.querySelectorAll("[data-shot-copy]").forEach((copy) => {
        copy.hidden = copy.getAttribute("data-shot-copy") !== key;
      });
      if (meta[key]) {
        if (badgeEl) badgeEl.textContent = meta[key].badge;
        if (captionEl) captionEl.textContent = meta[key].caption;
      }
    };
    showcase.querySelectorAll("[data-shot-tab]").forEach((btn) => {
      btn.addEventListener("click", () => selectShot(btn.getAttribute("data-shot-tab")));
    });
  }

  // 4. Use Cases Filter
  const filterBtns = document.querySelectorAll("[data-filter]");
  if (filterBtns.length) {
    filterBtns.forEach((btn) => {
      btn.addEventListener("click", () => {
        const filter = btn.getAttribute("data-filter");
        filterBtns.forEach((b) => b.setAttribute("aria-selected", b === btn ? "true" : "false"));
        document.querySelectorAll(".case-card").forEach((card) => {
          const cat = card.getAttribute("data-category");
          card.style.display = filter === "all" || cat === filter ? "" : "none";
        });
      });
    });
  }
});
