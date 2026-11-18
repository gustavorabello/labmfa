/* Profile interactions, served from the existing theme directory. */
/* Progressive enhancement: every reference remains visible without JavaScript. */
(() => {
  'use strict';

  function initializeProfile(root) {
    const buttons = Array.from(root.querySelectorAll('.person-keyword'));
    const entries = Array.from(root.querySelectorAll('.person-work-entry'));
    const reset = root.querySelector('.person-filter-reset');
    const status = root.querySelector('.person-filter-status');
    const results = root.querySelector('.person-filter-results');
    const timeline = root.querySelector('.person-timeline');
    const jumpLinks = root.querySelector('.person-jump-links');
    if (!buttons.length || !entries.length || !reset || !status || !results || !timeline) return;

    const topics = new Map(buttons.map(button => {
      if (button.dataset.tooltip) button.title = button.dataset.tooltip;
      return [button.dataset.topic, {
        label: button.textContent.trim(),
        matches: new Set((button.dataset.matches || '').trim().split(/\s+/).filter(Boolean))
      }];
    }));
    // Entries are listed in document order, so appending them back restores each type group.
    const homes = new Map(entries.map(entry => [entry, entry.parentElement]));
    let selected = null;

    function element(tag, className, text) {
      const node = document.createElement(tag);
      if (className) node.className = className;
      if (text !== undefined) node.textContent = text;
      return node;
    }

    function showTimeline(matches) {
      const years = new Map();
      // Array.prototype.sort is stable: same-year works keep their type order.
      matches.sort((a, b) => (Number(b.dataset.year) || 0) - (Number(a.dataset.year) || 0));
      for (const entry of matches) {
        const year = entry.dataset.year || 'Undated';
        if (!years.has(year)) years.set(year, []);
        years.get(year).push(entry);
      }
      const sections = [];
      for (const [year, works] of years) {
        const list = element('ul', 'person-publication-list');
        list.append(...works);
        const heading = element('h3', 'person-timeline-heading', year);
        heading.append(element('span', '', String(works.length)));
        const section = element('section', 'person-timeline-year');
        section.append(heading, list);
        sections.push(section);
      }
      timeline.replaceChildren(...sections);
    }

    function restoreGroups() {
      for (const entry of entries) homes.get(entry).append(entry);
      timeline.replaceChildren();
    }

    function applyFilter(topicId) {
      const topic = topics.get(topicId);
      selected = topic ? topicId : null;
      restoreGroups();
      if (topic) showTimeline(entries.filter(entry => topic.matches.has(entry.id)));
      results.hidden = Boolean(topic);
      timeline.hidden = !topic;
      if (jumpLinks) jumpLinks.hidden = Boolean(topic);
      for (const button of buttons) {
        button.setAttribute('aria-pressed', String(button.dataset.topic === selected));
      }
      reset.setAttribute('aria-pressed', String(!topic));
      status.textContent = topic
        ? `${topic.label} · ${topic.matches.size} of ${entries.length} references, newest first`
        : `${entries.length} ${entries.length === 1 ? 'reference' : 'references'}`;
    }

    for (const button of buttons) {
      button.addEventListener('click', () => {
        applyFilter(selected === button.dataset.topic ? null : button.dataset.topic);
      });
    }
    reset.addEventListener('click', () => applyFilter(null));
    applyFilter(null);
  }

  function initialize() {
    document.querySelectorAll('.person-profile').forEach(initializeProfile);
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', initialize, { once: true });
  } else {
    initialize();
  }
})();
