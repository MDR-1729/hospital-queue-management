(function () {
  const menuToggle = document.getElementById("menuToggle");
  const sidebar = document.getElementById("sidebar");
  if (menuToggle && sidebar) {
    menuToggle.addEventListener("click", function () {
      sidebar.classList.toggle("open");
    });
    document.addEventListener("click", function (event) {
      if (window.innerWidth <= 900 && sidebar.classList.contains("open") &&
          !sidebar.contains(event.target) && !menuToggle.contains(event.target)) {
        sidebar.classList.remove("open");
      }
    });
  }

  const organizationSelect = document.getElementById("organization");
  const branchSelect = document.getElementById("branch");
  const roleSelect = document.getElementById("role");
  const branchHint = document.querySelector("[data-branch-hint]");
  if (organizationSelect && branchSelect) {
    const filterBranches = function () {
      Array.from(branchSelect.options).forEach(function (option) {
        option.hidden = Boolean(option.dataset.organization) &&
          option.dataset.organization !== organizationSelect.value;
      });
      if (branchSelect.selectedOptions.length &&
          branchSelect.selectedOptions[0].hidden) branchSelect.value = "";
    };
    organizationSelect.addEventListener("change", filterBranches);
    filterBranches();
  }
  if (roleSelect && branchSelect) {
    const updateBranchRequirement = function () {
      const needsBranch = roleSelect.value === "STAFF";
      branchSelect.required = needsBranch;
      if (branchHint) {
        branchHint.textContent = needsBranch ? "Required for staff" : "Optional";
      }
    };
    roleSelect.addEventListener("change", updateBranchRequirement);
    updateBranchRequirement();
  }

  const serviceChart = document.querySelector("[data-donut-chart]");
  const serviceDataElement = document.getElementById("service-chart-data");
  if (serviceChart && serviceDataElement) {
    const services = JSON.parse(serviceDataElement.textContent);
    const total = services.reduce(function (sum, service) {
      return sum + service.value;
    }, 0);
    const radius = 43;
    const circumference = 2 * Math.PI * radius;
    let offset = 0;

    services.forEach(function (service, index) {
      if (!total || !service.value) return;

      const length = circumference * service.value / total;
      const slice = document.createElementNS("http://www.w3.org/2000/svg", "circle");
      slice.setAttribute("class", "donut-slice chart-point");
      slice.setAttribute("cx", "60");
      slice.setAttribute("cy", "60");
      slice.setAttribute("r", String(radius));
      slice.setAttribute("fill", "none");
      slice.setAttribute("stroke", service.color);
      slice.setAttribute("stroke-width", "18");
      slice.setAttribute("stroke-dasharray", length + " " + circumference);
      slice.setAttribute("stroke-dashoffset", String(-offset));
      slice.setAttribute("transform", "rotate(-90 60 60)");
      slice.setAttribute("tabindex", "0");
      slice.setAttribute("role", "button");
      slice.setAttribute("aria-pressed", "false");
      slice.setAttribute("aria-label", service.name + ", " + service.value + " tokens");
      slice.dataset.chartGroup = "services";
      slice.dataset.chartIndex = String(index);
      slice.dataset.chartLabel = service.name;
      slice.dataset.chartValue = String(service.value);
      serviceChart.appendChild(slice);
      offset += length;
    });
  }

  const chartPoints = document.querySelectorAll(".chart-point");
  document.querySelectorAll("[data-bar-height]").forEach(function (bar) {
    const height = Number(bar.dataset.barHeight);
    if (Number.isFinite(height)) {
      bar.querySelector(".bar-value").style.height =
        Math.min(100, Math.max(3, height)) + "%";
    }
  });
  document.querySelectorAll(".service-legend-row[data-chart-color]").forEach(function (row) {
    const swatch = row.querySelector(".mix-color");
    if (swatch) swatch.style.backgroundColor = row.dataset.chartColor;
  });

  const chartSelections = new Map();
  const chartPointerPreviews = new Map();
  const chartFocusPreviews = new Map();
  const chartDefaults = {
    activity: ["Hourly detail", "Hover over or select a bar to see its count."],
    services: ["Service detail", "Hover over or select a segment to see its count."]
  };
  const renderChartGroup = function (group) {
    const points = Array.from(document.querySelectorAll(
      '.chart-point[data-chart-group="' + group + '"]'
    ));
    const selectedIndex = chartSelections.get(group);
    let activeIndex = chartFocusPreviews.get(group);
    if (activeIndex === undefined) activeIndex = chartPointerPreviews.get(group);
    if (activeIndex === undefined) activeIndex = selectedIndex;

    points.forEach(function (item) {
      const active = activeIndex !== undefined && item.dataset.chartIndex === activeIndex;
      item.classList.toggle("is-active", active);
      item.classList.toggle("is-muted", activeIndex !== undefined && !active);
      item.setAttribute("aria-pressed", String(
        selectedIndex !== undefined && item.dataset.chartIndex === selectedIndex
      ));
    });

    const panel = document.querySelector('[data-chart-panel="' + group + '"]');
    if (!panel) return;
    const activePoint = points.find(function (item) {
      return item.dataset.chartIndex === activeIndex;
    });
    if (!activePoint) {
      const defaults = chartDefaults[group];
      if (defaults) {
        panel.querySelector("[data-chart-label]").textContent = defaults[0];
        panel.querySelector("[data-chart-value]").textContent = defaults[1];
      }
      return;
    }

    const count = Number(activePoint.dataset.chartValue);
    let detail = count + " tokens joined";
    if (group === "services") {
      const total = Number(panel.dataset.chartTotal);
      const percentage = total ? Math.round(count / total * 1000) / 10 : 0;
      detail = count + " tokens · " + percentage + "% of today's total";
    }
    panel.querySelector("[data-chart-label]").textContent = activePoint.dataset.chartLabel;
    panel.querySelector("[data-chart-value]").textContent = detail;
  };

  const chartPointFromEvent = function (event) {
    return event.target instanceof Element ? event.target.closest(".chart-point") : null;
  };
  document.addEventListener("pointerover", function (event) {
    const point = chartPointFromEvent(event);
    if (!point) return;
    chartPointerPreviews.set(point.dataset.chartGroup, point.dataset.chartIndex);
    renderChartGroup(point.dataset.chartGroup);
  });
  document.addEventListener("pointerout", function (event) {
    const point = chartPointFromEvent(event);
    if (!point) return;
    const nextPoint = event.relatedTarget instanceof Element
      ? event.relatedTarget.closest(".chart-point") : null;
    const group = point.dataset.chartGroup;
    if (nextPoint && nextPoint.dataset.chartGroup === group) return;
    chartPointerPreviews.delete(group);
    renderChartGroup(group);
  });
  document.addEventListener("focusin", function (event) {
    const point = chartPointFromEvent(event);
    if (!point) return;
    chartFocusPreviews.set(point.dataset.chartGroup, point.dataset.chartIndex);
    renderChartGroup(point.dataset.chartGroup);
  });
  document.addEventListener("focusout", function (event) {
    const point = chartPointFromEvent(event);
    if (!point) return;
    const nextPoint = event.relatedTarget instanceof Element
      ? event.relatedTarget.closest(".chart-point") : null;
    const group = point.dataset.chartGroup;
    if (nextPoint && nextPoint.dataset.chartGroup === group) return;
    chartFocusPreviews.delete(group);
    renderChartGroup(group);
  });
  document.addEventListener("click", function (event) {
    const point = chartPointFromEvent(event);
    if (!point) return;
    chartSelections.set(point.dataset.chartGroup, point.dataset.chartIndex);
    renderChartGroup(point.dataset.chartGroup);
  });
  document.addEventListener("keydown", function (event) {
    if ((event.key === "Enter" || event.key === " ") &&
        event.target.matches(".donut-slice")) {
      event.preventDefault();
      event.target.click();
    }
  });

  const display = document.querySelector("[data-display-url]");
  if (display) {
    const activeRoot = document.getElementById("activeTokens");
    const nextRoot = document.getElementById("nextTokens");
    let lastCalled = null;
    let initialized = false;
    const addText = function (parent, tag, className, value) {
      const element = document.createElement(tag);
      element.className = className;
      element.textContent = value;
      parent.appendChild(element);
      return element;
    };
    const refresh = async function () {
      const response = await fetch(display.dataset.displayUrl, { headers: { "Accept": "application/json" } });
      if (!response.ok) throw new Error("Live display could not load queue data.");
      const data = await response.json();
      activeRoot.replaceChildren();
      nextRoot.replaceChildren();
      if (!data.active.length) {
        addText(activeRoot, "div", "display-empty", "No patients are being seen right now.");
      }
      data.active.forEach(function (token) {
        const card = document.createElement("div");
        card.className = "display-token";
        addText(card, "strong", "", token.number);
        addText(card, "span", "", token.service);
        addText(card, "small", "", token.counter);
        activeRoot.appendChild(card);
      });
      if (!data.next.length) {
        addText(nextRoot, "span", "display-empty", "No one is waiting. You’re all caught up!");
      }
      data.next.forEach(function (token) {
        const item = document.createElement("div");
        item.className = "next-token";
        addText(item, "strong", "", token.number);
        addText(item, "span", "", token.service);
        nextRoot.appendChild(item);
      });
      const current = data.active.map(function (token) { return token.number; }).join(",");
      if (initialized && current && current !== lastCalled && "speechSynthesis" in window) {
        window.speechSynthesis.cancel();
        window.speechSynthesis.speak(new SpeechSynthesisUtterance("Now serving " + data.active[0].number));
      }
      lastCalled = current;
      initialized = true;
    };
    const tick = function () {
      refresh().catch(function (error) { console.error(error); });
    };
    tick();
    window.setInterval(tick, 5000);
    const clock = document.getElementById("displayClock");
    const updateClock = function () {
      if (clock) clock.textContent = new Intl.DateTimeFormat(undefined, {
        weekday: "short", hour: "numeric", minute: "2-digit"
      }).format(new Date());
    };
    updateClock();
    window.setInterval(updateClock, 30000);
  }

  const tracking = document.querySelector(".tracking-page[data-refresh-url]");
  if (tracking && document.querySelector(".status-waiting, .status-called, .status-serving")) {
    window.setTimeout(function () { window.location.reload(); }, 15000);
  }

  if (document.querySelector("[data-live-queue]")) {
    window.setInterval(async function () {
      try {
        const response = await fetch(window.location.href, { headers: { "Accept": "text/html" } });
        if (!response.ok) throw new Error("Live queue could not be refreshed.");
        const page = new DOMParser().parseFromString(await response.text(), "text/html");
        const updatedQueue = page.querySelector("[data-live-queue]");
        const currentQueue = document.querySelector("[data-live-queue]");
        if (currentQueue && updatedQueue) currentQueue.replaceWith(updatedQueue);
      } catch (error) {
        console.error(error);
      }
    }, 8000);
  }
})();
