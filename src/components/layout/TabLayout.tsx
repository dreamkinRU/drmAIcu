import React from 'react';
import { TabId } from '../../types';

interface TabLayoutProps {
  activeTab: TabId;
  children: React.ReactNode;
  bottomPad?: number;
}

export default function TabLayout({ activeTab, children, bottomPad = 96 }: TabLayoutProps) {
  return (
    <main className="flex-1 min-w-0 px-4 py-6 w-full" style={{ paddingBottom: bottomPad }}>
      {children}
    </main>
  );
}
