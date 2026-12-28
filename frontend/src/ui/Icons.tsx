/** Thin line icons (Lucide shapes): 18 px, stroke 1.75, current colour. Decorative: the button carries the label. */
function Line({ children, size = 18 }: { children: React.ReactNode; size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" className="line-icon">
      {children}
    </svg>
  )
}

export const UndoIcon = () => (
  <Line>
    <path d="M9 14 4 9l5-5" />
    <path d="M4 9h10.5a5.5 5.5 0 0 1 5.5 5.5a5.5 5.5 0 0 1-5.5 5.5H11" />
  </Line>
)

export const RedoIcon = () => (
  <Line>
    <path d="m15 14 5-5-5-5" />
    <path d="M20 9H9.5A5.5 5.5 0 0 0 4 14.5A5.5 5.5 0 0 0 9.5 20H13" />
  </Line>
)

/** copy-plus: two stacked rounded sheets with a small plus. */
export const DuplicateIcon = () => (
  <Line>
    <line x1="15" x2="15" y1="12" y2="18" />
    <line x1="12" x2="18" y1="15" y2="15" />
    <rect width="14" height="14" x="8" y="8" rx="2" ry="2" />
    <path d="M4 16c-1.1 0-2-.9-2-2V4c0-1.1.9-2 2-2h10c1.1 0 2 .9 2 2" />
  </Line>
)

export const MoreIcon = () => (
  <Line>
    <circle cx="12" cy="12" r="1" />
    <circle cx="19" cy="12" r="1" />
    <circle cx="5" cy="12" r="1" />
  </Line>
)

export const ChevronLeftIcon = () => (
  <Line>
    <path d="m15 18-6-6 6-6" />
  </Line>
)

export const ChevronDownIcon = ({ size = 14 }: { size?: number }) => (
  <Line size={size}>
    <path d="m6 9 6 6 6-6" />
  </Line>
)

export const PlusIcon = () => (
  <Line>
    <path d="M12 5v14M5 12h14" />
  </Line>
)

/** For the small round buttons on the graph: 12 px, drawn on a 12 grid so the 1.75 stroke stays 1.75 px and the shape sits dead centre. */
function Mini({ children }: { children: React.ReactNode }) {
  return (
    <svg width="12" height="12" viewBox="0 0 12 12" fill="none" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" aria-hidden="true" className="mini-icon">
      {children}
    </svg>
  )
}

export const MiniPlusIcon = () => (
  <Mini>
    <path d="M6 2.25v7.5M2.25 6h7.5" />
  </Mini>
)

export const MiniCrossIcon = () => (
  <Mini>
    <path d="M3 3l6 6M9 3l-6 6" />
  </Mini>
)

/** A small card with a plus: add a step. */
export const AddStepIcon = () => (
  <Line>
    <rect x="3" y="6" width="13" height="9" rx="2.5" />
    <path d="M19.5 15v6M16.5 18h6" />
  </Line>
)

/** Four corners: fit the whole graph in view. */
export const FitIcon = () => (
  <Line>
    <path d="M4 9V5a1 1 0 0 1 1-1h4M15 4h4a1 1 0 0 1 1 1v4M20 15v4a1 1 0 0 1-1 1h-4M9 20H5a1 1 0 0 1-1-1v-4" />
  </Line>
)

export const GearIcon = ({ size = 18 }: { size?: number }) => (
  <Line size={size}>
    <path d="M18.69 9.93 L21.46 10.38 L21.46 13.62 L18.69 14.07 L18.19 15.27 L19.84 17.54 L17.54 19.84 L15.27 18.19 L14.07 18.69 L13.62 21.46 L10.38 21.46 L9.93 18.69 L8.73 18.19 L6.46 19.84 L4.16 17.54 L5.81 15.27 L5.31 14.07 L2.54 13.62 L2.54 10.38 L5.31 9.93 L5.81 8.73 L4.16 6.46 L6.46 4.16 L8.73 5.81 L9.93 5.31 L10.38 2.54 L13.62 2.54 L14.07 5.31 L15.27 5.81 L17.54 4.16 L19.84 6.46 L18.19 8.73 Z" />
    <circle cx="12" cy="12" r="3" />
  </Line>
)

/** A lab flask (narrow neck, wide base): testing and demo views. */
export const FlaskIcon = () => (
  <Line>
    <path d="M9 3h6M10 3v6.5L4.6 18.6A1.6 1.6 0 0 0 6 21h12a1.6 1.6 0 0 0 1.4-2.4L14 9.5V3" />
    <path d="M7.2 15h9.6" />
  </Line>
)

/** Three linked nodes: show on the graph. */
export const GraphIcon = ({ size = 16 }: { size?: number }) => (
  <Line size={size}>
    <rect x="3" y="3" width="7" height="5" rx="1.5" />
    <rect x="14" y="16" width="7" height="5" rx="1.5" />
    <rect x="3" y="16" width="7" height="5" rx="1.5" />
    <path d="M6.5 8v8M6.5 12h11v4" />
  </Line>
)

/* ---- Step and transition panel icons (Lucide shapes) ---- */
const P = ({ d, size = 18 }: { d: string[]; size?: number }) => (
  <Line size={size}>
    {d.map((x, i) => (
      <path key={i} d={x} />
    ))}
  </Line>
)
export const ChevronRightIcon = () => <P size={16} d={['m9 18 6-6-6-6']} />
export const ChevronUpIcon = () => <P d={['m18 15-6-6-6 6']} />
export const ChevronDownSmIcon = () => <P size={16} d={['m6 9 6 6 6-6']} />
export const BackIcon = () => <P size={16} d={['m15 18-6-6 6-6']} />
export const InstructionsIcon = () => <P d={['M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z']} />
export const TransitionsIcon = () => <P d={['M16 3h5v5', 'M8 3H3v5', 'M12 22v-8.3a4 4 0 0 0-1.172-2.872L3 3', 'm15 9 6-6']} />
export const ToolsIcon = () => (
  <P d={['M14.7 6.3a1 1 0 0 0 0 1.4l1.6 1.6a1 1 0 0 0 1.4 0l3.77-3.77a6 6 0 0 1-7.94 7.94l-6.91 6.91a2.12 2.12 0 0 1-3-3l6.91-6.91a6 6 0 0 1 7.94-7.94l-3.76 3.76z']} />
)
export const PencilIcon = () => <P d={['M21.17 6.81a1 1 0 0 0-3.99-3.99L3.84 16.17a2 2 0 0 0-.5.83l-1.32 4.35a.5.5 0 0 0 .62.62l4.35-1.32a2 2 0 0 0 .83-.5z']} />
export const BracesIcon = () => (
  <P d={['M8 3H7a2 2 0 0 0-2 2v5a2 2 0 0 1-2 2 2 2 0 0 1 2 2v5c0 1.1.9 2 2 2h1', 'M16 21h1a2 2 0 0 0 2-2v-5c0-1.1.9-2 2-2a2 2 0 0 1-2-2V5a2 2 0 0 0-2-2h-1']} />
)
export const TrashIcon = () => <P d={['M3 6h18', 'M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6', 'M8 6V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2']} />
export const WarnIcon = ({ size = 18 }: { size?: number }) => <P size={size} d={['m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3', 'M12 9v4', 'M12 17h.01']} />
export const LocateIcon = () => (
  <Line>
    <rect width="8" height="8" x="3" y="3" rx="2" />
    <path d="M7 11v4a2 2 0 0 0 2 2h4" />
    <rect width="8" height="8" x="13" y="13" rx="2" />
  </Line>
)
export const FlagIcon = ({ size = 18 }: { size?: number }) => <P size={size} d={['M4 15s1-1 4-1 5 2 8 2 4-1 4-1V3s-1 1-4 1-5-2-8-2-4 1-4 1z', 'M4 22v-7']} />
export const ArrowRightIcon = ({ size = 18 }: { size?: number }) => <P size={size} d={['M5 12h14', 'm12 5 7 7-7 7']} />
export const AsteriskIcon = () => <P d={['M12 6v12', 'M17.196 9 6.804 15', 'm6.804 9 10.392 6']} />
export const XIcon = () => <P size={16} d={['M18 6 6 18', 'm6 6 12 12']} />
/** The copilot's sign, wherever it shows: twelve rays of three lengths. */
export const CopilotIcon = ({ size = 20 }: { size?: number }) => (
  <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" aria-hidden="true">
    {Array.from({ length: 12 }, (_, i) => (
      <path key={i} d={`M12 8.2V${[1.6, 4.6, 3][i % 3]}`} transform={`rotate(${30 * i} 12 12)`} />
    ))}
  </svg>
)
export const ArrowUpIcon = () => <P size={16} d={['M12 19V5', 'm5 12 7-7 7 7']} />
export const StopIcon = () => (
  <svg width="12" height="12" viewBox="0 0 12 12" aria-hidden="true">
    <rect x="1" y="1" width="10" height="10" rx="2" fill="currentColor" />
  </svg>
)
export const PersonIcon = () => <P size={16} d={['M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8z', 'M5 20c.6-3.6 3.4-5.5 7-5.5s6.4 1.9 7 5.5']} />
export const PhoneIcon = () => <P size={16} d={['M22 16.92v3a2 2 0 0 1-2.18 2 19.79 19.79 0 0 1-8.63-3.07 19.5 19.5 0 0 1-6-6 19.79 19.79 0 0 1-3.07-8.67A2 2 0 0 1 4.11 2h3a2 2 0 0 1 2 1.72 12.84 12.84 0 0 0 .7 2.81 2 2 0 0 1-.45 2.11L8.09 9.91a16 16 0 0 0 6 6l1.27-1.27a2 2 0 0 1 2.11-.45 12.84 12.84 0 0 0 2.81.7A2 2 0 0 1 22 16.92z']} />
export const SearchIcon = () => <P size={16} d={['m21 21-4.3-4.3', 'M11 19a8 8 0 1 0 0-16 8 8 0 0 0 0 16z']} />
export const CopyIcon = () => <P size={16} d={['M10 8h10a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H10a2 2 0 0 1-2-2V10a2 2 0 0 1 2-2z', 'M4 16a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h10a2 2 0 0 1 2 2']} />
export const CheckIcon = () => <P size={16} d={['M20 6 9 17l-5-5']} />
/** How a check came out: well, or no matter of this change. */
export const TickIcon = () => <P size={16} d={['M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18z', 'm8.5 12 2.5 2.5 4.5-5']} />
export const DashIcon = () => <P size={16} d={['M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18z', 'M8.5 12h7']} />
export const FileIcon = () => <P size={16} d={['M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z', 'M14 3v5h5M9 13h6M9 17h4']} />
export const NeverIcon = () => <P size={16} d={['M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18z', 'M5.6 5.6l12.8 12.8']} />
export const ShieldIcon = () => <P size={16} d={['M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z', 'm9 12 2 2 4-4']} />
/** The dock: its layouts, its groups. */
export const PanelLeftIcon = () => <P size={16} d={['M5 3h14a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2z', 'M9 3v18']} />
export const ChatOnlyIcon = () => <P size={16} d={['M5 3h14a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2z', 'M7 9h10M7 13h6']} />
export const SplitIcon = () => <P size={16} d={['M5 3h14a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2z', 'M12 3v18']} />
export const CanvasIcon = () => <P size={16} d={['M5 3h14a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2z', 'M7 8h4v3H7zM13 14h4v3h-4zM9 11v4.5h4']} />
export const ExpandIcon = () => <P size={16} d={['M15 3h6v6', 'M9 21H3v-6', 'M21 3l-7 7', 'M3 21l7-7']} />
export const ShrinkIcon = () => <P size={16} d={['M4 14h6v6', 'M20 10h-6V4', 'M14 10l7-7', 'M3 21l7-7']} />
export const HideRightIcon = () => <P size={16} d={['M5 3h14a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2z', 'M15 3v18', 'm8 9 3 3-3 3']} />
export const HistoryIcon = () => <P size={16} d={['M3 12a9 9 0 1 0 3-6.7L3 8', 'M3 3v5h5', 'M12 7v5l4 2']} />
export const RadarIcon = () => <P size={16} d={['M12 22a10 10 0 1 0 0-20 10 10 0 0 0 0 20z', 'M12 18a6 6 0 1 0 0-12 6 6 0 0 0 0 12z', 'M12 12l5-5', 'M12 14a2 2 0 1 0 0-4 2 2 0 0 0 0 4z']} />
export const RefreshIcon = () => <P size={16} d={['M20.5 12a8.5 8.5 0 1 1-2.5-6l2.5 2.5', 'M20.5 3v5.5H15']} />
export const MoonIcon = () => <P d={['M12 3a6 6 0 0 0 9 9 9 9 0 1 1-9-9z']} />
export const SunIcon = () => <P d={['M12 16a4 4 0 1 0 0-8 4 4 0 0 0 0 8z', 'M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M6.34 17.66l-1.41 1.41M19.07 4.93l-1.41 1.41']} />
