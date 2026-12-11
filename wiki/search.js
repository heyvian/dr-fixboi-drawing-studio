(() => {
  const input = document.querySelector('#manual-query');
  const status = document.querySelector('#manual-search-status');
  const results = document.querySelector('#manual-search-results');
  const chapters = [...document.querySelectorAll('#manual-chapters a')];
  const query = (new URLSearchParams(location.search).get('q') || '').trim();
  const edition = document.body.dataset.manualEdition === 'native' ? 'Native' : 'Web';
  input.value = query;
  if (!query) return;
  for (const link of document.querySelectorAll('.edition-switch')) {
    const url = new URL(link.href);
    url.searchParams.set('q', query);
    link.href = url.href;
  }

  const commonWords = new Set('a an and can could do for how i in is it my of on or the to was what when where which why with you your'.split(' '));
  const fold = (text) => text.normalize('NFKD').replace(/\p{Diacritic}/gu, '').toLowerCase()
    .replaceAll('colour', 'color').replaceAll('centre', 'center').replaceAll('storey', 'story')
    .replace(/\bcutting\b/g, 'clipping').replace(/[^a-z0-9]+/g, ' ').trim();
  const phrase = fold(query);
  const tokens = [...new Set(phrase.split(' ').filter((word) => word && !commonWords.has(word)))];
  if (!tokens.length) {
    status.textContent = 'Enter a control or topic such as hatch spacing, Rhino file, or export PDF.';
    return;
  }
  const clean = (text) => text.replace(/\s+/g, ' ').trim();
  const count = (text) => tokens.filter((token) => text.includes(token)).length;
  const limit = 24;

  async function readChapter(chapter) {
    const response = await fetch(chapter.href);
    if (!response.ok) throw Error('Could not load ' + chapter.textContent);
    const documentSource = document.createElement('template');
    documentSource.innerHTML = await response.text();
    const title = clean(chapter.textContent);
    return [...documentSource.content.querySelectorAll('article > section[id]')].map((section) => {
      const heading = clean(section.querySelector('h2').textContent);
      const href = new URL(chapter.href);
      href.hash = section.id;
      const passages = [...section.querySelectorAll('h3, p, li, tr, figcaption')]
        .map((element) => clean(element.textContent)).filter(Boolean);
      return { title, heading, href, passages };
    });
  }

  function rank(entry) {
    const heading = fold(entry.heading), title = fold(entry.title), text = fold(entry.passages.join(' '));
    const matches = count([heading, title, text].join(' '));
    const score = count(heading) * 5 + count(title) * 2 + count(text) +
      (heading.includes(phrase) ? 9 : title.includes(phrase) ? 5 : text.includes(phrase) ? 3 : 0);
    return { ...entry, matches, score };
  }

  function resultRow({ heading, href, title, passages }) {
    const row = document.createElement('li');
    const label = document.createElement('small');
    label.textContent = title;
    const link = document.createElement('a');
    link.href = href.href;
    link.textContent = heading;
    const paragraph = document.createElement('p');
    const [best = ''] = [...passages].sort((a, b) => count(fold(b)) - count(fold(a)));
    paragraph.textContent = best.length > 225 ? best.slice(0, 224).replace(/\s+\S*$/, '') + '…' : best;
    row.append(label, link, paragraph);
    return row;
  }

  status.textContent = `Searching the ${edition} guide…`;
  Promise.allSettled(chapters.map(readChapter)).then((responses) => {
    const sections = responses.flatMap((response) => response.status === 'fulfilled' ? response.value : []);
    if (!sections.length) {
      status.textContent = 'Search could not load the chapters. Use the chapter links below or try again.';
      return;
    }
    const scored = sections.map(rank);
    const fullMatches = scored.filter(({ matches }) => matches === tokens.length);
    const matches = fullMatches.length ? fullMatches :
      scored.filter((section) => section.matches >= Math.max(1, Math.ceil(tokens.length / 2)));
    matches.sort((a, b) => b.matches - a.matches || b.score - a.score);
    results.replaceChildren(...matches.slice(0, limit).map(resultRow));
    const countLabel = matches.length === 1 ? '1 result' : matches.length + ' results';
    const resultLabel = matches.length > limit ? 'Showing the first ' + limit + ' of ' + countLabel : countLabel;
    status.textContent = matches.length
      ? `${resultLabel} for “${query}”.${fullMatches.length ? '' : ' These sections match some of your search terms.'}`
      : `No results for “${query}”. Try a shorter term or browse the chapters below.`;
    if (responses.some((response) => response.status === 'rejected'))
      status.textContent += ' Some chapters could not be loaded.';
  });
})();
