/* Shared behaviour for every HeatScape page:
 *  - the season (summer by default, winter via ?season=winter) is applied to <body data-season>;
 *    pages react through the "seasonchange" event (detail = 'summer' | 'winter');
 *  - the header city menu (#citySelect) lists every city in GDP order and opens its map.
 */
(function () {
  // One season at a time, chosen on the city map; every visit starts in summer.
  // ?season=winter in the address (kept there by the map page) reopens a winter view.
  const param = new URLSearchParams(location.search).get('season');
  let season = param === 'winter' ? 'winter' : 'summer';

  function apply(next, notify) {
    season = next;
    document.body.dataset.season = next;
    for (const id of ['summerMode', 'winterMode']) {
      const button = document.getElementById(id);
      if (button) button.setAttribute('aria-pressed', String(id === next + 'Mode'));
    }
    // Keep the choice in the address so a reload or a shared link stays in that season.
    if (notify && document.body.dataset.city) {
      const url = new URL(location.href);
      if (next === 'winter') url.searchParams.set('season', 'winter'); else url.searchParams.delete('season');
      history.replaceState(history.state, '', url);
    }
    if (notify) document.dispatchEvent(new CustomEvent('seasonchange', {detail: next}));
  }

  window.HeatSeason = {
    get: () => season,
    set: next => { if (next !== season) apply(next, true); },
  };

  function init() {
    apply(season, false);
    for (const [id, value] of [['summerMode', 'summer'], ['winterMode', 'winter']]) {
      const button = document.getElementById(id);
      if (button) button.addEventListener('click', () => window.HeatSeason.set(value));
    }
    const select = document.getElementById('citySelect');
    if (select) {
      const current = new URLSearchParams(location.search).get('city') || document.body.dataset.city || '';
      fetch('cities/views.json').then(r => r.json()).then(views => {
        select.innerHTML = '';
        if (!current) select.append(new Option('Choose a city', '', true, true));
        for (const [slug, city] of Object.entries(views)) select.append(new Option(city.name, slug));
        if (current) select.value = current;
        select.addEventListener('change', () => {
          const slug = select.value;
          if (!slug) return;
          location.href = 'shade.html?city=' + slug + (season === 'winter' ? '&season=winter' : '');
        });
      }).catch(() => {});
    }
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();
})();
