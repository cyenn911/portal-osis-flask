(function () {
  "use strict";

  // Mobile navigation drawer toggle with Escape key and focus return
  var menuBtn = document.querySelector("[data-menu-toggle]");
  var drawer = document.getElementById("mobile-nav-drawer");

  if (menuBtn && drawer) {
    var closeMenu = function (returnFocus) {
      drawer.hidden = true;
      menuBtn.setAttribute("aria-expanded", "false");
      if (returnFocus) {
        menuBtn.focus();
      }
    };

    menuBtn.addEventListener("click", function () {
      var isOpen = !drawer.hidden;
      if (isOpen) {
        closeMenu(false);
      } else {
        drawer.hidden = false;
        menuBtn.setAttribute("aria-expanded", "true");
      }
    });

    document.addEventListener("keydown", function (event) {
      if (event.key === "Escape" && !drawer.hidden) {
        closeMenu(true);
      }
    });
  }

  // Collapsible panels (e.g. Tambah Kegiatan form in admin dashboard)
  var toggles = document.querySelectorAll("[data-collapse-toggle]");
  toggles.forEach(function (btn) {
    var targetId = btn.getAttribute("data-collapse-toggle");
    var panel = targetId ? document.getElementById(targetId) : null;
    if (!panel) return;

    btn.addEventListener("click", function () {
      var isHidden = panel.hidden;
      panel.hidden = !isHidden;
      btn.setAttribute("aria-expanded", isHidden ? "true" : "false");
      if (isHidden) {
        var firstInput = panel.querySelector("input, select, textarea");
        if (firstInput) firstInput.focus();
      }
    });

    document.addEventListener("keydown", function (event) {
      if (event.key === "Escape" && !panel.hidden && panel.contains(document.activeElement)) {
        panel.hidden = true;
        btn.setAttribute("aria-expanded", "false");
        btn.focus();
      }
    });
  });

  // Dismissible flash alerts
  var closeBtns = document.querySelectorAll("[data-dismiss-alert]");
  closeBtns.forEach(function (btn) {
    btn.addEventListener("click", function () {
      var box = btn.closest(".alert-box");
      if (box) box.remove();
    });
  });

  // Confirm prompts on destructive actions
  var confirmForms = document.querySelectorAll("form[data-confirm]");
  confirmForms.forEach(function (form) {
    form.addEventListener("submit", function (event) {
      var msg = form.getAttribute("data-confirm");
      if (msg && !window.confirm(msg)) {
        event.preventDefault();
      }
    });
  });

  // Loading state feedback on form submit (R-27)
  var loadingForms = document.querySelectorAll("form[data-loading-label]");
  loadingForms.forEach(function (form) {
    form.addEventListener("submit", function () {
      if (!form.checkValidity()) return;
      var submitBtn = form.querySelector('button[type="submit"]');
      var loadingLabel = form.getAttribute("data-loading-label");
      if (submitBtn && loadingLabel) {
        submitBtn.setAttribute("aria-busy", "true");
        submitBtn.disabled = true;
        submitBtn.textContent = loadingLabel;
      }
    });
  });
})();
