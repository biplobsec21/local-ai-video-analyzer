/*
 * Every tool in the app, in menu order: the ONE place a tool is registered.
 * The sidebar and the home page are built from this list.
 *
 * To add a tool:
 *   1. Make a folder app/static/tools/<id>/ with an index.html (copy tools/download/ to start).
 *      Its own scripts and styles go in that folder too.
 *   2. Add an entry below.
 * The server opens /<id> from that folder by itself, so nothing else needs changing.
 *
 *   id          folder name and URL (/<id>): lowercase letters, digits and dashes
 *   name        shown in the sidebar and on the home page
 *   description one sentence for the home page
 *   icon        a name from shared/icons.js
 *   soon        true while the tool is only a placeholder ("Coming soon" on the home page)
 */
export const TOOLS = [
  {
    id: 'topics',
    name: 'Topic Search',
    description: 'Type a topic any way you like, such as Friday, Ramadan or Shab-e-Qadr, and get the best talks, quotes, footage, downloads and reels you have for it.',
    icon: 'search',
  },
  {
    id: 'footage-analyzer',
    name: 'Footage Analyzer',
    description: 'Tag, describe, transcribe and caption your videos with AI that runs on this Mac.',
    icon: 'film',
  },
  {
    id: 'scholars',
    name: 'Scholars',
    description: 'Talks by scholars, kept apart from your footage: each one filed by topic with a summary, key points, its best quotes and hooks to open a reel with.',
    icon: 'book',
  },
  {
    id: 'download',
    name: 'Download Any Content',
    description: 'Download Facebook and Instagram reels, TikTok and YouTube videos and Pinterest pins into folders you choose, and keep track of what is saved.',
    icon: 'download',
  },
  {
    id: 'reel-generator',
    name: 'Reel Generator',
    description: 'Turn a narration into a reel: transcribe it, match footage from your analyzed library, add animated subtitles and export.',
    icon: 'reel',
  },
  {
    id: 'exported-items',
    name: 'Exported Items',
    description: 'Every finished video on this Mac by folder, with the channels and playlists each one is already on.',
    icon: 'stack',
  },
  {
    id: 'platforms',
    name: 'Platforms',
    description: 'Connect your YouTube, Facebook, TikTok and Instagram accounts and upload your reels to them.',
    icon: 'share',
  },
  {
    id: 'time-sheet',
    name: 'Time Sheet',
    description: 'Every upload and scheduled video on all your channels and Pages by day and time, with each one a click away to check or change its time.',
    icon: 'calendar',
  },
  {
    id: 'image-generation',
    name: 'Image Generation library',
    description: 'Make high-quality pictures and YouTube thumbnails on this Mac with ComfyUI: from a prompt, from reference pictures, or in the style of a picture you like.',
    icon: 'image',
  },
];

export const toolPath = (tool) => `/${tool.id}`;
