/** First `max` code points, counted like Python's len(); String.slice can cut an emoji into a lone surrogate, which the API rejects. */
export const clip = (text: string, max: number): string => Array.from(text).slice(0, max).join('');
