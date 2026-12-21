/* Whose trends a YouTube channel looks at ("us", "bd"...). Each channel keeps its own country, the same one in its Trends
   section on Platforms and on Topic Search. */
const KEY = 'pfRadarRegion'; // alone: the one country every channel shared before; where a channel without its own starts
export const regionOf = (channel) => localStorage.getItem(`${KEY}:${channel}`) || localStorage.getItem(KEY) || 'us';
export const setRegion = (channel, region) => localStorage.setItem(`${KEY}:${channel}`, region);
