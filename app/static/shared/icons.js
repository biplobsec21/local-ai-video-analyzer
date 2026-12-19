/* Icons for the shared layout and the tool registry (24×24, drawn with strokes). */
const PATHS = {
  search: '<circle cx="10.5" cy="10.5" r="6"/><path d="M20 20l-5.2-5.2M10.5 8v5M8 10.5h5"/>',
  book: '<path d="M12 6.5C10 5.2 7 5 4 5v13c3 0 6 .2 8 1.5 2-1.3 5-1.5 8-1.5V5c-3 0-6 .2-8 1.5zm0 0v13"/>',
  home: '<path d="M4 11l8-6 8 6v8a1 1 0 01-1 1h-4v-6H9v6H5a1 1 0 01-1-1z"/>',
  film: '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M7 4v16M17 4v16M3 9h4M3 15h4M17 9h4M17 15h4"/>',
  download: '<path d="M12 4v12m0 0l-4-4m4 4l4-4M4 18v1a1 1 0 001 1h14a1 1 0 001-1v-1"/>',
  panel: '<rect x="3.5" y="4.5" width="17" height="15" rx="2.5"/><path d="M9.5 4.5v15"/>',
  arrow: '<path d="M5 12h14M13 6l6 6-6 6"/>',
  tools: '<rect x="4" y="4" width="7" height="7" rx="1.5"/><rect x="13" y="4" width="7" height="7" rx="1.5"/><rect x="4" y="13" width="7" height="7" rx="1.5"/><rect x="13" y="13" width="7" height="7" rx="1.5"/>',
  clock: '<circle cx="12" cy="12" r="8"/><path d="M12 8v4l3 2"/>',
  calendar: '<rect x="3.5" y="5" width="17" height="15" rx="2.5"/><path d="M3.5 10h17M8 3v4M16 3v4M12 13.5v2.5l1.8 1"/>',
  reel: '<rect x="3" y="5" width="18" height="14" rx="2.5"/><path d="M3 9.5h18M7.5 5l2 4.5M13 5l2 4.5M10 13v3.5l3.2-1.75z"/>',
  stack: '<rect x="4" y="9" width="16" height="11" rx="2"/><path d="M6.5 6h11M9 3h6M8.5 14.5l2.3 2.3 4.7-4.6"/>',
  share: '<circle cx="6" cy="12" r="2.5"/><circle cx="18" cy="6" r="2.5"/><circle cx="18" cy="18" r="2.5"/><path d="M8.2 10.8l7.6-3.6M8.2 13.2l7.6 3.6"/>',
  settings: '<circle cx="12" cy="12" r="3"/><path d="M12 3v2.5M12 18.5V21M3 12h2.5M18.5 12H21M5.6 5.6l1.8 1.8M16.6 16.6l1.8 1.8M5.6 18.4l1.8-1.8M16.6 7.4l1.8-1.8"/>',
  image: '<rect x="3" y="5" width="15" height="14" rx="2.5"/><circle cx="8.5" cy="10" r="1.6"/><path d="M18 15l-4-4-8.5 8M19.5 2.5v5M17 5h5"/>',
};

export function icon(name, cls = 'ic') {
  return `<svg class="${cls}" viewBox="0 0 24 24" aria-hidden="true">${PATHS[name] || PATHS.tools}</svg>`;
}
