import { useLayoutEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';

interface TooltipProps {
  children: React.ReactNode;
  text: string;
  position?: 'top' | 'bottom' | 'left' | 'right';
}

// Портал в document.body + position:fixed: тултип не обрезается overflow-контейнерами
// (например, overflow-x-hidden у nav в SideRail) и не прячется под соседними слоями.
export default function Tooltip({ children, text, position = 'bottom' }: TooltipProps) {
  const anchorRef = useRef<HTMLDivElement>(null);
  const tipRef = useRef<HTMLDivElement>(null);
  const [visible, setVisible] = useState(false);
  const [style, setStyle] = useState<React.CSSProperties>({ visibility: 'hidden' });

  useLayoutEffect(() => {
    if (!visible || !anchorRef.current || !tipRef.current) return;
    const rect = anchorRef.current.getBoundingClientRect();
    const tip = tipRef.current.getBoundingClientRect();
    const m = 8;
    let s: React.CSSProperties;
    if (position === 'right') {
      s = { left: rect.right + m, top: rect.top + rect.height / 2, transform: 'translateY(-50%)' };
      if (rect.right + m + tip.width > window.innerWidth - m) {
        s = { left: rect.left - m, top: rect.top + rect.height / 2, transform: 'translate(-100%, -50%)' };
      }
    } else if (position === 'left') {
      s = { left: rect.left - m, top: rect.top + rect.height / 2, transform: 'translate(-100%, -50%)' };
      if (rect.left - m - tip.width < m) {
        s = { left: rect.right + m, top: rect.top + rect.height / 2, transform: 'translateY(-50%)' };
      }
    } else if (position === 'top') {
      s = { left: rect.left + rect.width / 2, top: rect.top - m, transform: 'translate(-50%, -100%)' };
    } else {
      s = { left: rect.left + rect.width / 2, top: rect.bottom + m, transform: 'translateX(-50%)' };
    }
    const left = Number(s.left ?? 0);
    const top = Number(s.top ?? 0);
    if (position === 'top' || position === 'bottom') {
      s.left = Math.min(Math.max(left, m), Math.max(m, window.innerWidth - tip.width - m));
    } else {
      s.top = Math.min(Math.max(top, m), Math.max(m, window.innerHeight - tip.height - m));
    }
    setStyle(s);
  }, [visible, position, text]);

  if (typeof document === 'undefined') {
    return <div className="relative">{children}</div>;
  }

  return (
    <div
      ref={anchorRef}
      className="relative"
      onMouseEnter={() => setVisible(true)}
      onMouseLeave={() => setVisible(false)}
      onFocus={() => setVisible(true)}
      onBlur={() => setVisible(false)}
    >
      {children}
      {visible && createPortal(
        <div
          ref={tipRef}
          role="tooltip"
          style={style}
          className="fixed z-[9999] px-3 py-2 bg-gray-900 border border-gray-700 rounded-lg text-xs text-gray-300 whitespace-nowrap pointer-events-none shadow-xl"
        >
          {text}
        </div>,
        document.body,
      )}
    </div>
  );
}
