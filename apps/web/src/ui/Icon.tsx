import type { ReactNode } from 'react'

const PATHS = {
  workflow: <><circle cx="4" cy="4" r="2" /><circle cx="12" cy="12" r="2" /><path d="M4 6v3a3 3 0 0 0 3 3h3" /></>,
  runs: <><path d="M5 3.5v9l7-4.5z" /></>,
  recording: <><circle cx="8" cy="8" r="5.5" /><circle cx="8" cy="8" r="2" fill="currentColor" stroke="none" /></>,
  search: <><circle cx="7" cy="7" r="4" /><path d="m10 10 3.5 3.5" /></>,
  audit: <><path d="M3.5 2.5h9v11h-9zM6 6h4M6 8.5h4M6 11h2.5" /></>,
  settings: <><path d="M2.5 5h6M12 5h1.5M2.5 11H4M7.5 11h6" /><circle cx="10.25" cy="5" r="1.75" /><circle cx="5.75" cy="11" r="1.75" /></>,
  menu: <path d="M2.5 4.5h11M2.5 8h11M2.5 11.5h11" />,
  close: <path d="m4 4 8 8M12 4l-8 8" />,
  open: <><path d="M9.5 3H13v3.5M13 3 7.5 8.5" /><path d="M11.5 9.5V13h-8.5V4.500h3.5" /></>,
  type: <><rect x="1.5" y="4.5" width="13" height="7" /><path d="M4.5 6.500v3" /></>,
  choose: <><rect x="2.5" y="3.5" width="11" height="9" /><path d="m5.5 7 2.5 2.500L10.5 7" /></>,
  click: <path d="m4 2.5 8.5 5-3.7 1L7 12.500z" />,
  read: <path d="M2.5 4h11M2.5 7h11M2.5 10h7" />,
  check: <path d="m3.5 8.5 3 3 6-7" />,
  set: <path d="M3.5 6h9M3.5 10h9" />,
  branch: <><path d="M8 13.500V9L4 4.500M8 9l4-4.5" /><path d="M4 7.500v-3h3M9 4.500h3v3" /></>,
  other: <circle cx="8" cy="8" r="1.5" fill="currentColor" stroke="none" />,
  cross: <path d="m4.5 4.5 7 7M11.5 4.500l-7 7" />,
  question: <><path d="M5.8 6a2.2 2.2 0 1 1 3.3 1.900C8.3 8.4 8 8.8 8 9.7" /><path d="M8 12v.1" /></>,
  minus: <path d="M4.5 8h7" />,
  repair: <><path d="M13 5a5.3 5.3 0 0 0-9.7 1M3 11a5.3 5.3 0 0 0 9.7-1" /><path d="M13.2 2.500V5.200h-2.700M2.8 13.500v-2.700h2.7" /></>,
  save: <><path d="M8 2.500v7M5 7l3 3 3-3" /><path d="M2.5 10.500v3h11v-3" /></>,
  plus: <path d="M8 3v10M3 8h10" />,
  up: <path d="M8 13V3.500M4 7.500l4-4 4 4" />,
  down: <path d="M8 3v9.500M4 8.500l4 4 4-4" />,
  chevron: <path d="m6 3.5 4.5 4.500L6 12.5" />,
  warning: <><path d="M8 2.5 14 13H2z" /><path d="M8 6.500v3M8 11.200v.1" /></>,
  upload: <><path d="M8 10V3M5 5.5 8 2.500l3 3" /><path d="M2.5 10v3.500h11V10" /></>,
} satisfies Record<string, ReactNode>

export type IconName = keyof typeof PATHS

export function Icon({ name, size = 16 }: { name: IconName; size?: number }) {
  return (
    <svg
      className="icon"
      width={size}
      height={size}
      viewBox="0 0 16 16"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.5"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      {PATHS[name]}
    </svg>
  )
}
