import { useEffect, useRef, type ReactNode } from 'react';

interface Props {
  /** Over the map; without a map the tool takes the full width as a plain block. */
  over: boolean;
  open: boolean;
  onOpen: (open: boolean) => void;
  children: ReactNode;
}

/** The open tool with its report and assistant. Hidden, it stays mounted, so forms and running analyses are kept. */
export default function ToolPanel({ over, open, onOpen, children }: Props) {
  const shown = !over || open;
  const before = useRef(shown);
  useEffect(() => {
    if (before.current === shown) return;
    before.current = shown;
    document.getElementById(shown ? 'tool-panel-hide' : 'tool-panel-show')?.focus();
  }, [shown]);

  return (
    <>
      <div className={`tool-panel${over ? ' over' : ''}`} hidden={!shown}>
        {children}
      </div>
      {!shown && (
        <button type="button" id="tool-panel-show" className="btn btn-small" onClick={() => onOpen(true)}>
          Show tool
        </button>
      )}
    </>
  );
}
