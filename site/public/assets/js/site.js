// Rajni Indian Cuisine - small vanilla JS for the public site.
// 1) "Open now / Closed" badge from the hours in config.json (restaurant's timezone)
// 2) Mobile nav toggle   3) Menu search + category jump bar
(function () {
  "use strict";

  var DAYS = ["sun", "mon", "tue", "wed", "thu", "fri", "sat"];
  var DAY_LABEL = { sun: "Sun", mon: "Mon", tue: "Tue", wed: "Wed", thu: "Thu", fri: "Fri", sat: "Sat" };

  function toMin(hhmm) { var p = hhmm.split(":"); return +p[0] * 60 + +p[1]; }

  function fmt(min) {
    var h = Math.floor(min / 60) % 24, m = min % 60;
    var s = (h % 12 || 12) + (m ? ":" + (m < 10 ? "0" : "") + m : "");
    return s + (h < 12 ? " AM" : " PM");
  }

  // Current weekday + minutes-since-midnight in the restaurant's timezone, so a
  // visitor in another timezone still sees the right status.
  // Testing hook: ?now=tue-1330 forces a day/time.
  function nowInTz(tz) {
    var forced = /[?&]now=([a-z]{3})-(\d{2})(\d{2})/.exec(location.search);
    if (forced) return { day: DAYS.indexOf(forced[1]), min: +forced[2] * 60 + +forced[3] };
    var parts = {};
    new Intl.DateTimeFormat("en-US", { timeZone: tz, weekday: "short", hour: "2-digit", minute: "2-digit", hourCycle: "h23" })
      .formatToParts(new Date()).forEach(function (p) { parts[p.type] = p.value; });
    return { day: DAYS.indexOf(parts.weekday.toLowerCase().slice(0, 3)), min: (+parts.hour % 24) * 60 + +parts.minute };
  }

  // Ranges for a day as [startMin, endMin]; a range closing past midnight
  // (e.g. 17:00-01:00) gets end > 1440.
  function ranges(hours, dayIdx) {
    return (hours[DAYS[(dayIdx + 7) % 7]] || []).map(function (r) {
      var s = toMin(r[0]), e = toMin(r[1]);
      return [s, e <= s ? e + 1440 : e];
    });
  }

  function status(data) {
    var now = nowInTz(data.tz), i, r, list;
    // Open today, or still open from a late-night range that started yesterday?
    list = ranges(data.hours, now.day);
    for (i = 0; i < list.length; i++) {
      r = list[i];
      if (now.min >= r[0] && now.min < r[1]) return { open: true, text: "Open now · until " + fmt(r[1]) };
    }
    list = ranges(data.hours, now.day - 1);
    for (i = 0; i < list.length; i++) {
      if (now.min + 1440 < list[i][1]) return { open: true, text: "Open now · until " + fmt(list[i][1]) };
    }
    // Closed: find the next opening in the coming week.
    for (var d = 0; d < 7; d++) {
      list = ranges(data.hours, now.day + d);
      for (i = 0; i < list.length; i++) {
        if (d > 0 || list[i][0] > now.min) {
          var when = d === 0 ? "today " : d === 1 ? "tomorrow " : DAY_LABEL[DAYS[(now.day + d) % 7]] + " ";
          return { open: false, text: "Closed · opens " + when + fmt(list[i][0]) };
        }
      }
    }
    return { open: false, text: "Closed" };
  }

  var dataEl = document.getElementById("hours-data");
  if (dataEl) {
    var data = JSON.parse(dataEl.textContent);
    var st = status(data);
    document.querySelectorAll(".js-open-status").forEach(function (el) {
      el.textContent = st.text;
      el.classList.add(st.open ? "is-open" : "is-closed");
    });
    var today = DAYS[nowInTz(data.tz).day];
    document.querySelectorAll('tr[data-day="' + today + '"]').forEach(function (tr) { tr.classList.add("is-today"); });
    var todayRanges = ranges(data.hours, DAYS.indexOf(today));
    document.querySelectorAll(".js-today-hours").forEach(function (el) {
      el.textContent = todayRanges.length
        ? todayRanges.map(function (r) { return fmt(r[0]) + " – " + fmt(r[1]); }).join(", ")
        : "Closed today";
    });
  }

  document.querySelectorAll(".js-year").forEach(function (el) { el.textContent = new Date().getFullYear(); });

  // Mobile nav
  var toggle = document.querySelector(".nav-toggle");
  if (toggle) {
    toggle.addEventListener("click", function () {
      var open = document.body.classList.toggle("nav-open");
      toggle.setAttribute("aria-expanded", open);
      toggle.setAttribute("aria-label", open ? "Close menu" : "Open menu");
    });
  }

  // Catering form: Netlify redirects back with ?sent=1
  if (/[?&]sent=1/.test(location.search)) {
    var sent = document.querySelector(".form-sent");
    if (sent) sent.hidden = false;
  }

  // Menu search + jump bar
  var search = document.getElementById("menu-search");
  if (!search) return;
  var sections = Array.prototype.slice.call(document.querySelectorAll(".menu-section"));
  var chips = {};
  document.querySelectorAll(".jump-bar a").forEach(function (a) { chips[a.dataset.target] = a; });

  search.addEventListener("input", function () {
    var words = search.value.toLowerCase().trim().split(/\s+/).filter(Boolean);
    var total = 0;
    sections.forEach(function (sec) {
      var shown = 0;
      sec.querySelectorAll(".menu-item").forEach(function (li) {
        var hay = li.dataset.search;
        var match = words.every(function (w) { return hay.indexOf(w) !== -1; });
        li.hidden = !match;
        if (match) shown++;
      });
      sec.hidden = shown === 0;
      chips[sec.id].classList.toggle("is-empty", shown === 0);
      total += shown;
    });
    document.getElementById("menu-empty").hidden = total > 0;
  });

  // Highlight the chip for the section currently on screen and keep it visible.
  function setActive(id) {
    Object.keys(chips).forEach(function (k) { chips[k].classList.toggle("is-active", k === id); });
    var chip = chips[id], bar = chip && chip.parentNode;
    if (bar) bar.scrollTo({ left: chip.offsetLeft - bar.clientWidth / 2 + chip.clientWidth / 2, behavior: "smooth" });
  }
  if ("IntersectionObserver" in window) {
    var io = new IntersectionObserver(function (entries) {
      entries.forEach(function (e) { if (e.isIntersecting) setActive(e.target.id); });
    }, { rootMargin: "-45% 0px -50% 0px" });
    sections.forEach(function (s) { io.observe(s); });
  }
})();
