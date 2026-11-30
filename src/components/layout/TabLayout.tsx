import React from 'react';
import { TabId } from '../../types';

interface TabLayoutProps {
  activeTab: TabId;
  children: React.ReactNode;
}

export default function TabLayout({ activeTab, children }: TabLayoutProps) {
  return (
    <main className="flex-1 min-w-0 px-4 py-6 pb-24 w-full">
      {children}
    </main>
  );
}
