// Menu icons: plain 24-unit line drawings, always beside or behind a text label, so they are hidden from
// assistive technology.
const PATHS = {
  dashboard: "M4 4h7v9H4zM13 4h7v5h-7zM13 11h7v9h-7zM4 15h7v5H4z",
  map: "M9 4 3 6.5v13.5l6-2.5 6 2.5 6-2.5V4l-6 2.5zM9 4v13.5M15 6.5V20",
  customers: "M4 21V5l8-2v18M12 9h8v12M2 21h20M7 8h2M7 12h2M7 16h2M15 13h2M15 17h2",
  meter: "M12 21a9 9 0 1 1 0-18 9 9 0 0 1 0 18zM12 12l3.5-3.5M7 12h.01M12 7h.01M17 12h.01M9 16.5h6",
  box: "M3 7.5 12 3l9 4.5v9L12 21l-9-4.5zM3 7.5l9 4.5 9-4.5M12 12v9M7.5 5.25l9 4.5",
  job: "M8 5H5v16h14V5h-3M9 3h6v4H9zM8.5 14l2.5 2.5 4.5-5",
  chart: "M4 4v16h16M8 16v-4M12 16V8M16 16v-6",
  alert: "M12 3.5 2.5 20h19zM12 10v4.5M12 17.2v.1",
  signal: "M12 13v8M8.5 21h7M12 11.5v.01M8.5 14a5 5 0 0 1 0-6M15.5 14a5 5 0 0 0 0-6M5.7 16.8a9 9 0 0 1 0-11.6M18.3 16.8a9 9 0 0 0 0-11.6",
  tools: "M14.5 6.5a4 4 0 0 1 5-3.5L17 5.5 18.5 7 21 4.5a4 4 0 0 1-5 5L7.5 18a2 2 0 0 1-3-3zM5 5l4 4",
  users: "M9 11a3.5 3.5 0 1 0 0-7 3.5 3.5 0 0 0 0 7zM2.5 20a6.5 6.5 0 0 1 13 0M16 4.3a3.5 3.5 0 0 1 0 6.4M18 14.5a6.5 6.5 0 0 1 3.5 5.5",
  settings: "M4 7h9M17 7h3M4 17h3M11 17h9M15 9.5a2.5 2.5 0 1 0 0-5 2.5 2.5 0 0 0 0 5zM9 19.5a2.5 2.5 0 1 0 0-5 2.5 2.5 0 0 0 0 5z",
  collapse: "M14 6l-6 6 6 6M19 6l-6 6 6 6",
  expand: "M10 6l6 6-6 6M5 6l6 6-6 6",
  chevron: "M6 9l6 6 6-6",
} as const;

export type IconName = keyof typeof PATHS;

export function Icon({ name }: { name: IconName }) {
  return (
    <svg className="icon" viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" strokeWidth="1.8"
      strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false"><path d={PATHS[name]} /></svg>
  );
}
