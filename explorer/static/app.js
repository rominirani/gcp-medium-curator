"use strict";

(function () {
  const state = {
    track: "all",
    editorsOnly: false,
    readTime: "",
    hasCode: false,
    hasGithub: false,
    q: "",
  };

  const trackPillsEl = document.getElementById("track-pills");
  const articlesGridEl = document.getElementById("articles-grid");
  const resultsCountEl = document.getElementById("results-count");
  const updatedAtEl = document.getElementById("updated-at");
  const archiveBadgeEl = document.getElementById("archive-badge");
  const aiModeBadgeEl = document.getElementById("ai-mode-badge");

  const searchInputEl = document.getElementById("search-input");
  const readTimeSelectEl = document.getElementById("read-time-select");
  const hasCodeCheckEl = document.getElementById("has-code-check");
  const hasGithubCheckEl = document.getElementById("has-github-check");
  const clearFiltersBtn = document.getElementById("clear-filters-btn");

  const askFormEl = document.getElementById("ask-form");
  const askInputEl = document.getElementById("ask-input");
  const askStatusEl = document.getElementById("ask-status");
  const askResultsEl = document.getElementById("ask-results");

  let searchTimer = null;

  function makePill(text, className) {
    const span = document.createElement("span");
    span.className = "pill " + className;
    span.textContent = text;
    return span;
  }

  function formatDate(isoStr) {
    if (!isoStr) {
      return "";
    }
    return isoStr.slice(0, 10);
  }

  function renderTrackPills(tracksMap, archiveTotal) {
    trackPillsEl.replaceChildren();

    const definitions = [
      { label: "All (" + archiveTotal + ")", track: "all", editorsOnly: false },
      { label: "Editor's Picks", track: "all", editorsOnly: true },
    ];

    Object.keys(tracksMap).forEach(function (trackName) {
      definitions.push({
        label: trackName + " (" + tracksMap[trackName] + ")",
        track: trackName,
        editorsOnly: false,
      });
    });

    definitions.forEach(function (item) {
      const btn = document.createElement("button");
      btn.type = "button";
      const isActive =
        state.editorsOnly === item.editorsOnly && state.track === item.track;
      btn.className = isActive ? "track-btn active" : "track-btn";
      btn.textContent = item.label;
      btn.addEventListener("click", function () {
        state.track = item.track;
        state.editorsOnly = item.editorsOnly;
        fetchArticles();
      });
      trackPillsEl.appendChild(btn);
    });
  }

  function renderArticles(articles) {
    articlesGridEl.replaceChildren();

    if (!articles || articles.length === 0) {
      const empty = document.createElement("div");
      empty.className = "empty-state";
      empty.textContent = "No articles matched these filters. Try clearing one filter.";
      articlesGridEl.appendChild(empty);
      return;
    }

    articles.forEach(function (art) {
      const card = document.createElement("article");
      card.className = "article-card";

      const badges = document.createElement("div");
      badges.className = "card-badges";
      badges.appendChild(makePill(art.track, "pill-blue"));

      if (art.is_editors_pick) {
        badges.appendChild(makePill("Editor's Pick", "pill-mint"));
      } else if (art.is_hidden_gem) {
        badges.appendChild(makePill("Hidden Gem", "pill-amber"));
      }
      if (art.has_code) {
        badges.appendChild(makePill("Code", "pill-slate"));
      }
      if (art.has_github) {
        badges.appendChild(makePill("GitHub", "pill-slate"));
      }
      card.appendChild(badges);

      const h3 = document.createElement("h3");
      const link = document.createElement("a");
      link.setAttribute("href", art.go_path + "?src=explorer&fmt=browse");
      link.setAttribute("target", "_blank");
      link.setAttribute("rel", "noopener noreferrer");
      link.textContent = art.title;
      h3.appendChild(link);
      card.appendChild(h3);

      const meta = document.createElement("div");
      meta.className = "card-meta";
      meta.textContent =
        art.author + " | " + formatDate(art.pub_date) + " | " + art.read_time_min + " min read";
      card.appendChild(meta);

      const excerpt = document.createElement("p");
      excerpt.className = "card-excerpt";
      const snippet = art.excerpt || "";
      excerpt.textContent = snippet.length > 220 ? snippet.slice(0, 217) + "..." : snippet;
      card.appendChild(excerpt);

      if (art.tags && art.tags.length > 0) {
        const tagRow = document.createElement("div");
        tagRow.className = "card-tags";
        art.tags.slice(0, 4).forEach(function (tag) {
          const chip = document.createElement("span");
          chip.className = "tag-chip";
          chip.textContent = tag;
          tagRow.appendChild(chip);
        });
        card.appendChild(tagRow);
      }

      articlesGridEl.appendChild(card);
    });
  }

  function buildArticlesQuery() {
    const params = new URLSearchParams();
    if (state.track && state.track !== "all") {
      params.set("track", state.track);
    }
    if (state.editorsOnly) {
      params.set("editors_pick", "1");
    }
    if (state.readTime) {
      params.set("read_time", state.readTime);
    }
    if (state.hasCode) {
      params.set("has_code", "1");
    }
    if (state.hasGithub) {
      params.set("has_github", "1");
    }
    if (state.q.trim()) {
      params.set("q", state.q.trim());
    }
    const qs = params.toString();
    return qs ? "/api/articles?" + qs : "/api/articles";
  }

  async function fetchArticles() {
    try {
      const resp = await fetch(buildArticlesQuery());
      if (!resp.ok) {
        resultsCountEl.textContent = "Could not load articles right now.";
        return;
      }
      const data = await resp.json();
      archiveBadgeEl.textContent = data.archive_total + " archived posts";
      aiModeBadgeEl.textContent = data.gemini_enabled ? "Gemini AI Enabled" : "Smart Keyword Mode";
      resultsCountEl.textContent =
        "Showing " + data.total + " of " + data.archive_total + " archived articles";
      updatedAtEl.textContent = data.updated_at ? "Updated: " + data.updated_at : "";

      renderTrackPills(data.tracks || {}, data.archive_total || 0);
      renderArticles(data.articles || []);
    } catch (_err) {
      resultsCountEl.textContent = "Network error loading articles.";
    }
  }

  function renderAskResults(payload) {
    askResultsEl.replaceChildren();
    const results = payload.results || [];
    const modeLabel = payload.mode === "gemini" ? "Gemini AI Match" : "Smart Keyword Match";

    if (results.length === 0) {
      askStatusEl.textContent = "No close matches found for that topic. Try broader GCP keywords.";
      return;
    }

    askStatusEl.textContent =
      "Top " + results.length + " recommendation(s) via " + modeLabel + ":";

    results.forEach(function (item) {
      const card = document.createElement("div");
      card.className = "ask-card";

      const badge = makePill(item.track + " | " + item.read_time_min + " min", "pill-blue");
      card.appendChild(badge);

      const h3 = document.createElement("h3");
      const link = document.createElement("a");
      link.setAttribute("href", item.go_path + "?src=explorer&fmt=ai_search");
      link.setAttribute("target", "_blank");
      link.setAttribute("rel", "noopener noreferrer");
      link.textContent = item.title;
      h3.appendChild(link);
      card.appendChild(h3);

      const reason = document.createElement("p");
      reason.className = "ask-reason";
      reason.textContent = item.reason;
      card.appendChild(reason);

      const meta = document.createElement("div");
      meta.className = "card-meta";
      meta.textContent = "By " + item.author;
      card.appendChild(meta);

      askResultsEl.appendChild(card);
    });
  }

  async function submitAsk(queryText) {
    const cleaned = queryText.trim();
    if (cleaned.length < 2) {
      askStatusEl.textContent = "Enter at least 2 characters.";
      return;
    }

    askStatusEl.textContent = "Searching archived community articles...";
    askResultsEl.replaceChildren();

    try {
      const resp = await fetch("/api/ask", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ query: cleaned }),
      });
      const data = await resp.json();
      if (!resp.ok) {
        askStatusEl.textContent = data.error || "Search failed. Please try again.";
        return;
      }
      renderAskResults(data);
    } catch (_err) {
      askStatusEl.textContent = "Network error running search.";
    }
  }

  searchInputEl.addEventListener("input", function () {
    state.q = searchInputEl.value;
    if (searchTimer) {
      clearTimeout(searchTimer);
    }
    searchTimer = setTimeout(fetchArticles, 180);
  });

  readTimeSelectEl.addEventListener("change", function () {
    state.readTime = readTimeSelectEl.value;
    fetchArticles();
  });

  hasCodeCheckEl.addEventListener("change", function () {
    state.hasCode = hasCodeCheckEl.checked;
    fetchArticles();
  });

  hasGithubCheckEl.addEventListener("change", function () {
    state.hasGithub = hasGithubCheckEl.checked;
    fetchArticles();
  });

  clearFiltersBtn.addEventListener("click", function () {
    state.track = "all";
    state.editorsOnly = false;
    state.readTime = "";
    state.hasCode = false;
    state.hasGithub = false;
    state.q = "";

    searchInputEl.value = "";
    readTimeSelectEl.value = "";
    hasCodeCheckEl.checked = false;
    hasGithubCheckEl.checked = false;
    fetchArticles();
  });

  askFormEl.addEventListener("submit", function (event) {
    event.preventDefault();
    submitAsk(askInputEl.value);
  });

  document.querySelectorAll(".chip").forEach(function (chip) {
    chip.addEventListener("click", function () {
      const q = chip.getAttribute("data-query") || "";
      askInputEl.value = q;
      submitAsk(q);
    });
  });

  fetchArticles();
})();
