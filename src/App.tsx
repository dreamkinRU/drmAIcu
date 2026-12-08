import { useState, useEffect, useRef } from 'react';
import WarningIcon from './components/ui/WarningIcon';
import { TabId } from './types';
import { agentStore } from './utils/constants';
import { storage, STORAGE_KEYS } from './utils/storage';
import { useLogs } from './hooks/useLogs';
import { useCodeIssues } from './hooks/useCodeIssues';
import { useTasks } from './hooks/useTasks';
import { useAgents } from './hooks/useAgents';
import { useConsole } from './hooks/useConsole';
import { useMD } from './hooks/useMD';
import { useOllama } from './hooks/useOllama';
import { usePatches } from './hooks/usePatches';
import { useProject } from './hooks/useProject';
import Header from './components/layout/Header';
import SideRail from './components/layout/SideRail';
import SettingsModal from './components/layout/SettingsModal';
import BuildToast from './components/ui/BuildToast';
import Footer from './components/layout/Footer';
import TabLayout from './components/layout/TabLayout';
import { usePrefs } from './utils/prefs';
import { footerHeightPx } from './utils/layout';
import { canMergePr } from './components/tabs/updatePresentation';
import { useVersionWatch, type VersionWatch } from './hooks/useVersionWatch';
import { useNow } from './hooks/useNow';
import { t } from './i18n';
import { mergePrError } from './components/updates/mergeError';
import ConsoleTab from './components/tabs/ConsoleTab';
import PanelTab from './components/tabs/PanelTab';
import ProjectTab from './components/tabs/ProjectTab';
import AgentsTab from './components/tabs/AgentsTab';
import ProvidersTab from './components/tabs/ProvidersTab';
import MDTab from './components/tabs/MDTab';
import CodeTab from './components/tabs/CodeTab';
import LogsTab from './components/tabs/LogsTab';
import TasksTab from './components/tabs/TasksTab';
import PatchesTab from './components/tabs/PatchesTab';
import PluginsTab from './components/tabs/PluginsTab';
import SkillsTab from './components/tabs/SkillsTab';
import RepositoriesTab from './components/tabs/RepositoriesTab';
import McpTab from './components/tabs/McpTab';
import UpdateWizardTab from './components/tabs/UpdateWizardTab';
import VoiceTab from './components/tabs/VoiceTab';
import ScreenTab from './components/tabs/ScreenTab';
import AutoTab from './components/tabs/AutoTab';
import RouterTab from './components/tabs/RouterTab';
import FailoverTab from './components/tabs/FailoverTab';
import VibeTab from './components/tabs/VibeTab';
import SandboxTab from './components/tabs/SandboxTab';
import { usePlugins } from './hooks/usePlugins';
import { useSkills } from './hooks/useSkills';
import { restartSystem as restartSystemApi, loadAppVersionApi, callWithConfirmation } from './services/api';

function UpdateAvailableToast({ watch, footerH, versionTag }: { watch: VersionWatch; footerH: number; versionTag: string | null }) {
  const now = useNow(1000);
  const checkFrac = watch.lastCheckAt ? Math.min(1, Math.max(0, (now - watch.lastCheckAt) / watch.pollIntervalMs)) : 0;
  return (
    <div className="fixed right-5 z-50 w-80 rounded-xl border border-amber-500/50 bg-gray-900/95 backdrop-blur-md p-4 shadow-2xl space-y-3" style={{ bottom: footerH + 24 }}>
      <div className="flex items-start justify-between gap-2">
        <div className="text-sm font-bold text-amber-300">⬇ {t('toast.newVersion')}: v{watch.toastVersion}#{watch.versions?.last_pr?.remote ?? 'manual'}</div>
        <button type="button" onClick={watch.dismissToast} className="text-gray-500 hover:text-white text-sm leading-none">✕</button>
      </div>
      <p className="text-xs text-gray-400">GitHub origin/main · {t('shell.actual')}: v{versionTag ?? '…'}. Обновление применяется только по вашей команде.</p>
      <div className="flex justify-end gap-2">
        <button type="button" onClick={watch.dismissToast} className="px-3 py-1.5 rounded-lg text-xs font-semibold bg-gray-800 border border-gray-700 text-gray-300 hover:border-gray-500">
          {t('toast.close')}
        </button>
        <button type="button" onClick={watch.openUpdates} data-testid="toast-open-updates" className="relative px-3 py-1.5 rounded-lg text-xs font-bold bg-amber-500/20 border border-amber-500/60 text-amber-300 hover:bg-amber-500/30">
          <svg aria-hidden="true" viewBox="0 0 100 100" preserveAspectRatio="none" fill="none" className="absolute -inset-[2px] w-[calc(100%+4px)] h-[calc(100%+4px)] pointer-events-none">
            <rect x="1" y="1" width="98" height="98" rx="9" stroke="#fbbf24" strokeWidth="2" vectorEffect="non-scaling-stroke" strokeLinecap="round" pathLength={100} strokeDasharray={`${Math.round(checkFrac * 100)} 100`} />
          </svg>
          <span className="relative">{t('toast.openUpdates')}</span>
        </button>
      </div>
    </div>
  );
}

export default function App() {
  const [activeTab, setActiveTab] = useState<TabId>(() => {
    const saved = storage.get(STORAGE_KEYS.ACTIVE_TAB) as TabId | null;
    if (!saved || saved === 'models') return 'console';
    return saved;
  });
  // === Хуки состояния ===
  const { logs, addLog, clearIssues } = useLogs();
  // Версия оболочки — из /api/version (единый источник version.py), без хардкода в UI.
  const [appVersion, setAppVersion] = useState<string | null>(null);
  const [appVersionPr, setAppVersionPr] = useState<number | null>(null);
  const [incomingRequest, setIncomingRequest] = useState(0);
  const [incomingBusy, setIncomingBusy] = useState(false);
  useEffect(() => { void loadAppVersionApi().then(r => { setAppVersion(r.version); setAppVersionPr(r.lastPr); }); }, []);
  // v4.1.120#353 — версия + последний влитый PR; #manual если PR-номер не определился (ручные коммиты)
  const versionTag = appVersion ? `${appVersion} #${appVersionPr ?? 'manual'}` : null;
  const pluginCtl = usePlugins(activeTab === 'plugins');
  const skillsCtl = useSkills(activeTab === 'skills');
  const { codeIssues, fixCodeIssue, fixAll } = useCodeIssues();
  const {
    taskList, newTaskText, setNewTaskText,
    newTaskPriority, setNewTaskPriority,
    newTaskCategory, setNewTaskCategory,
    addTask, toggleTask, deleteTask,
    codeTasks, generalTasks, completedTasks,
  } = useTasks();
  const {
    agents, pipelines, addPipeline, deletePipeline,
    activeAgentId, setActiveAgentId, activeAgent,
    activePipelineId, setActivePipelineId, activePipeline,
    showAgentStore, setShowAgentStore,
    toggleAgent, setJudgeAgent, updateAgent, recordAgentStats, addAgent, deleteAgent, importAgent,
  } = useAgents();
  const {
    consolePrompt, setConsolePrompt, consoleLoading,
    providerMode, setProviderMode, selectedModel, setSelectedModel,
    bionicUrl, setBionicUrl, bionicModels,
    lmstudioUrl, setLmstudioUrl, lmstudioModels,
    strataUrl, setStrataUrl, strataModels,
    contextFiles, setContextFiles,
    includeLogs, setIncludeLogs,
    includeCodeIssues, setIncludeCodeIssues,
    exportingPatch, hasPatchCandidate, exportPatchToPatches,
    lastPrompt, consoleMetrics, runAiTask, stopAiTask, retryLastTask,
  } = useConsole(addLog, activeAgent, agents, activeAgentId, activePipeline, codeIssues, recordAgentStats);
  const {
    selectedMDFile, mdContent, setMdContent, mdFileExists,
    loadRealMDFile, saveRealMDFile,
  } = useMD();
  const {
    ollamaUrl, setOllamaUrl, providers, setProviders,
    ollamaStatus, ollamaModels, ollamaProcesses,
    installedModels, newModelName, setNewModelName, isPulling, pullModel,
  } = useOllama(activeTab === 'models');
  const {
    patches, patchStats, selectedPatch, patchPreview, applyingPatch,
    patchFilter, setPatchFilter, patchLog,
    previewPatch, applyPatch, rollbackLastPatch,
    archivePatch, deletePatch, applyAllPending,
    setSelectedPatch, setPatchPreview,
  } = usePatches(addLog, activeTab === 'patches');
  const {
    projectFiles, projectStats, projectLoading,
    projectSearch, setProjectSearch,
    projectDuplicatesOnly, setProjectDuplicatesOnly,
    projectImportantOnly, setProjectImportantOnly,
    projectFilters, toggleFilter, clearFilters,
    sortField, sortDir, toggleSort,
    selectedFiles, toggleFileSelection, selectAll, deselectAll,
    cleanupMode, setCleanupMode,
    history, rollbackLast,
    archiveFiles, showArchiveModal, setShowArchiveModal, loadArchive, restoreFile,
    selectedProjectFile, setSelectedProjectFile,
    projectFileContent, projectFileLoading,
    showPreviewModal, setShowPreviewModal,
    filteredProjectFiles,
    scanProject, openProjectFilePreview, bulkAction,
    cleanupV2Files, cleanupV2Summary, cleanupV2Loading,
    cleanupV2Selected, toggleCleanupV2Item, selectAllCleanupV2Safe,
    cleanupV2Notice, runCleanupV2Scan, applyCleanupV2,
  } = useProject();

  // === Локальное состояние ===
  const [restarting, setRestarting] = useState(false);
  const [restartError, setRestartError] = useState<string | null>(null);
  const [providerFilter, setProviderFilter] = useState<'all' | 'online' | 'offline'>('all');
  const [newPatchPopup, setNewPatchPopup] = useState<any | null>(null);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const seenPatchFilesRef = useRef<Set<string>>(new Set());
  const returnTabRef = useRef<TabId | null>(null);
  const versionWatch = useVersionWatch(setActiveTab, activeTab);
  const prMergeFailed = !!(versionWatch.mergeResult && !versionWatch.mergeResult.success);
  const prefs = usePrefs();
  const footerH = footerHeightPx(prefs.blocks);
  const activeAgentsCount = agents.filter(a => a.enabled).length;
  const actionsCount = (patchStats?.pending || 0) + (versionWatch.updateAvailable ? 1 : 0) + (versionWatch.frontendStale ? 1 : 0);

  // === Эффекты ===
  useEffect(() => {
    storage.set(STORAGE_KEYS.ACTIVE_TAB, activeTab);
  }, [activeTab]);

  useEffect(() => {
    if (!patches || patches.length === 0) return;
    const unseenPending = patches.find(
      (p: any) => !p.is_applied && !p.error && !seenPatchFilesRef.current.has(p.filename)
    );
    if (unseenPending && !newPatchPopup) {
      seenPatchFilesRef.current.add(unseenPending.filename);
      setNewPatchPopup(unseenPending);
    }
  }, [patches, newPatchPopup]);

  // ПРИМЕЧАНИЕ: секундный таймер часов удалён — он вызывал setstate раз в 1 c и
  // перерисовывал всё дерево приложения (дрожание элементов страницы).
  useEffect(() => {
    if ('scrollRestoration' in history) {
      history.scrollRestoration = 'manual';
    }
    if (activeTab === 'project' && projectFiles.length > 0) {
      const saved = storage.get(STORAGE_KEYS.SCROLL_PROJECT);
      if (saved) {
        window.scrollTo({ top: parseInt(saved, 10), behavior: 'auto' });
        storage.remove(STORAGE_KEYS.SCROLL_PROJECT);
      }
    }
    if (activeTab === 'patches' && patches.length > 0) {
      const saved = storage.get(STORAGE_KEYS.SCROLL_PATCHES);
      if (saved) {
        window.scrollTo({ top: parseInt(saved, 10), behavior: 'auto' });
        storage.remove(STORAGE_KEYS.SCROLL_PATCHES);
      }
    }
  }, [activeTab, projectFiles, patches]);

  // === Обработчики ===
  const toggleProvider = (name: string) => {
    setProviders(prev => prev.map(p => (p.name === name ? { ...p, enabled: !p.enabled } : p)));
  };

  const triggerSilentRestart = async () => {
    setRestarting(true);
    setRestartError(null);
    try {
      const r = await callWithConfirmation((tok) => restartSystemApi(tok), 'Перезапустить систему?');
      if (r && r.success === false) {
        setRestarting(false);
        setRestartError(r.error || 'Рестарт не выполнен');
        window.setTimeout(() => setRestartError(null), 8000);
        return;
      }
    } catch {
      // сервер уже перезапускается
    }
    const waitAndReload = () => {
      setTimeout(async () => {
        try {
          const r = await fetch('/api/status');
          if (r.ok) {
            window.location.reload();
            return;
          }
        } catch {}
        waitAndReload();
      }, 2000);
    };
    setTimeout(waitAndReload, 4000);
  };

  const applyPatchWithAutoRestart = async (patch: any) => {
    await Promise.resolve(applyPatch(patch));
    const needsRestart =
      (typeof patch?.target_file === 'string' && patch.target_file.includes('.py')) ||
      (Array.isArray(patch?.operations) && patch.operations.some((o: any) => String(o?.target_file || '').endsWith('.py')));
    if (needsRestart) {
      triggerSilentRestart();
    }
  };

  const handleRestart = async () => {
    triggerSilentRestart();
  };

  // === Рендер ===
  return (
    <div className="min-h-screen bg-gray-950 text-white flex flex-col text-base">
      <Header
        activeTab={activeTab}
        version={versionTag}
        remoteVersion={versionWatch.remoteVersion}
        remotePr={versionWatch.versions?.last_pr?.remote ?? null}
        openPrs={versionWatch.openPrs}
        updateAvailable={versionWatch.updateAvailable}
        frontendStale={versionWatch.frontendStale}
        onRebuildFrontend={() => void versionWatch.doRebuildFrontend()}
        rebuildingFrontend={versionWatch.rebuildingFrontend}
        rebuildResult={versionWatch.rebuildResult}
        onSkipVersion={versionWatch.skipVersion}
        actionsCount={actionsCount}
        incomingBusy={incomingBusy}
        applyingPatch={applyingPatch}
        lastCheckAt={versionWatch.lastCheckAt}
        checkIntervalMs={versionWatch.pollIntervalMs}
        setActiveTab={setActiveTab}
        onIncomingUpdate={() => { setActiveTab('updates'); setIncomingRequest(n => n + 1); }}
      />

      <div className="flex flex-1 min-h-0 w-full">
      <SideRail
        activeTab={activeTab}
        setActiveTab={setActiveTab}
        badges={{
          agentsActive: activeAgentsCount,
          agentsTotal: agents.length,
          patchesPending: patchStats?.pending || 0,
          updateAvailable: versionWatch.updateAvailable,
        }}
        onOpenSettings={() => setSettingsOpen(true)}
      />

      <TabLayout activeTab={activeTab} bottomPad={footerH + 24}>
        {activeTab === 'console' && (
          <ConsoleTab
            consolePrompt={consolePrompt}
            setConsolePrompt={setConsolePrompt}
            consoleLoading={consoleLoading}
            agents={agents}
            pipelines={pipelines}
            projectFiles={projectFiles}
            codeIssues={codeIssues}
            contextFiles={contextFiles}
            setContextFiles={setContextFiles}
            includeLogs={includeLogs}
            setIncludeLogs={setIncludeLogs}
            includeCodeIssues={includeCodeIssues}
            setIncludeCodeIssues={setIncludeCodeIssues}
            exportingPatch={exportingPatch}
            hasPatchCandidate={hasPatchCandidate}
            exportPatchToPatches={exportPatchToPatches}
            activeAgentId={activeAgentId}
            setActiveAgentId={setActiveAgentId}
            activePipelineId={activePipelineId}
            setActivePipelineId={setActivePipelineId}
            providerMode={providerMode}
            setProviderMode={setProviderMode}
            selectedModel={selectedModel}
            setSelectedModel={setSelectedModel}
            installedModels={installedModels}
            bionicModels={bionicModels}
            lmstudioModels={lmstudioModels}
            strataModels={strataModels}
            lastPrompt={lastPrompt}
            consoleMetrics={consoleMetrics}
            runAiTask={runAiTask}
            stopAiTask={stopAiTask}
            retryLastTask={retryLastTask}
          />
        )}

        {activeTab === 'panel' && (
          <PanelTab
            agents={agents}
            providers={providers}
            installedModels={installedModels}
            patchStats={patchStats}
          />
        )}

        {activeTab === 'project' && (
          <ProjectTab
            projectFiles={projectFiles}
            projectStats={projectStats}
            projectLoading={projectLoading}
            projectSearch={projectSearch}
            setProjectSearch={setProjectSearch}
            projectDuplicatesOnly={projectDuplicatesOnly}
            setProjectDuplicatesOnly={setProjectDuplicatesOnly}
            projectImportantOnly={projectImportantOnly}
            setProjectImportantOnly={setProjectImportantOnly}
            projectFilters={projectFilters}
            toggleFilter={toggleFilter}
            clearFilters={clearFilters}
            sortField={sortField}
            sortDir={sortDir}
            toggleSort={toggleSort}
            selectedFiles={selectedFiles}
            toggleFileSelection={toggleFileSelection}
            selectAll={selectAll}
            deselectAll={deselectAll}
            cleanupMode={cleanupMode}
            setCleanupMode={setCleanupMode}
            history={history}
            rollbackLast={rollbackLast}
            archiveFiles={archiveFiles}
            showArchiveModal={showArchiveModal}
            setShowArchiveModal={setShowArchiveModal}
            loadArchive={loadArchive}
            restoreFile={restoreFile}
            selectedProjectFile={selectedProjectFile}
            projectFileContent={projectFileContent}
            projectFileLoading={projectFileLoading}
            showPreviewModal={showPreviewModal}
            setShowPreviewModal={setShowPreviewModal}
            filteredProjectFiles={filteredProjectFiles}
            scanProject={scanProject}
            openProjectFilePreview={openProjectFilePreview}
            bulkAction={bulkAction}
            cleanupV2Files={cleanupV2Files}
            cleanupV2Summary={cleanupV2Summary}
            cleanupV2Loading={cleanupV2Loading}
            cleanupV2Selected={cleanupV2Selected}
            toggleCleanupV2Item={toggleCleanupV2Item}
            selectAllCleanupV2Safe={selectAllCleanupV2Safe}
            cleanupV2Notice={cleanupV2Notice}
            runCleanupV2Scan={runCleanupV2Scan}
            applyCleanupV2={applyCleanupV2}
          />
        )}

        {activeTab === 'agents' && (
          <AgentsTab
            agents={agents}
            pipelines={pipelines}
            addPipeline={addPipeline}
            deletePipeline={deletePipeline}
            activeAgentId={activeAgentId}
            setActiveAgentId={setActiveAgentId}
            activePipelineId={activePipelineId}
            setActivePipelineId={setActivePipelineId}
            setActiveTab={setActiveTab}
            showAgentStore={showAgentStore}
            setShowAgentStore={setShowAgentStore}
            toggleAgent={toggleAgent}
            setJudgeAgent={setJudgeAgent}
            updateAgent={updateAgent}
            addAgent={addAgent}
            deleteAgent={deleteAgent}
            importAgent={importAgent}
            agentStore={agentStore}
            installedModels={installedModels}
            bionicModels={bionicModels}
            lmstudioModels={lmstudioModels}
            strataModels={strataModels}
          />
        )}

        {activeTab === 'providers' && (
          <ProvidersTab
            providers={providers}
            providerFilter={providerFilter}
            setProviderFilter={setProviderFilter}
            providerMode={providerMode}
            setProviderMode={setProviderMode}
            selectedModel={selectedModel}
            setSelectedModel={setSelectedModel}
            installedModels={installedModels}
            bionicUrl={bionicUrl}
            setBionicUrl={setBionicUrl}
            bionicModels={bionicModels}
            lmstudioUrl={lmstudioUrl}
            setLmstudioUrl={setLmstudioUrl}
            lmstudioModels={lmstudioModels}
            strataUrl={strataUrl}
            setStrataUrl={setStrataUrl}
            strataModels={strataModels}
            ollamaStatus={ollamaStatus}
            ollamaUrl={ollamaUrl}
            setOllamaUrl={setOllamaUrl}
            ollamaProcesses={ollamaProcesses}
            toggleProvider={toggleProvider}
            setActiveTab={setActiveTab}
            installedModelsCount={installedModels.length}
            newModelName={newModelName}
            setNewModelName={setNewModelName}
            isPulling={isPulling}
            pullModel={pullModel}
          />
        )}

        {activeTab === 'md' && (
          <MDTab
            selectedMDFile={selectedMDFile}
            mdContent={mdContent}
            setMdContent={setMdContent}
            mdFileExists={mdFileExists}
            loadRealMDFile={loadRealMDFile}
            saveRealMDFile={saveRealMDFile}
          />
        )}

        {activeTab === 'code' && (
          <CodeTab
            codeIssues={codeIssues}
            fixCodeIssue={fixCodeIssue}
            fixAll={fixAll}
          />
        )}

        {activeTab === 'logs' && <LogsTab logs={logs} onClearIssues={clearIssues} />}

        {activeTab === 'plugins' && (
          <PluginsTab
            dataWarnings={pluginCtl.dataWarnings}
            plugins={pluginCtl.plugins}
            catalog={pluginCtl.catalog}
            confirmations={pluginCtl.confirmations}
            activity={pluginCtl.activity}
            loading={pluginCtl.loading}
            notice={pluginCtl.notice}
            setNotice={pluginCtl.setNotice}
            refresh={pluginCtl.refresh}
            install={pluginCtl.install}
            enable={pluginCtl.enable}
            disable={pluginCtl.disable}
            uninstall={pluginCtl.uninstall}
            grantAll={pluginCtl.grantAll}
            decide={pluginCtl.decide}
            addLog={addLog}
          />
        )}

        {activeTab === 'repositories' && (
          <RepositoriesTab
            plugins={pluginCtl.plugins}
            refresh={pluginCtl.refresh}
            setActiveTab={setActiveTab}
            addLog={addLog}
          />
        )}

        {activeTab === 'voice' && <VoiceTab />}
        {activeTab === 'vibe' && <VibeTab />}
        {activeTab === 'mcp' && <McpTab />}
        {activeTab === 'screen' && <ScreenTab />}
        {activeTab === 'auto' && <AutoTab />}
        {activeTab === 'router' && <RouterTab />}
        {activeTab === 'failover' && <FailoverTab />}
        {activeTab === 'sandbox' && <SandboxTab />}
        {activeTab === 'skills' && (
          <SkillsTab ctl={skillsCtl} addLog={addLog} />
        )}

        <div hidden={activeTab !== 'updates'}>
          <UpdateWizardTab appVersion={versionTag} visible={activeTab === 'updates'} incomingRequest={incomingRequest} onBusyChange={setIncomingBusy} onOpenRepositories={() => setActiveTab('repositories')} patchLog={patchLog} skippedVersions={versionWatch.skippedVersions} onUnskipVersion={versionWatch.unskipVersion} sharedVersions={versionWatch.versions} onRefreshVersions={versionWatch.refreshNow} />
        </div>

        {activeTab === 'tasks' && (
          <TasksTab
            taskList={taskList}
            newTaskText={newTaskText}
            setNewTaskText={setNewTaskText}
            newTaskPriority={newTaskPriority}
            setNewTaskPriority={setNewTaskPriority}
            newTaskCategory={newTaskCategory}
            setNewTaskCategory={setNewTaskCategory}
            addTask={addTask}
            toggleTask={toggleTask}
            deleteTask={deleteTask}
            codeTasks={codeTasks}
            generalTasks={generalTasks}
          />
        )}

        {activeTab === 'patches' && (
          <PatchesTab
            patches={patches}
            patchStats={patchStats}
            selectedPatch={selectedPatch}
            patchPreview={patchPreview}
            applyingPatch={applyingPatch}
            patchFilter={patchFilter}
            setPatchFilter={setPatchFilter}
            patchLog={patchLog}
            previewPatch={previewPatch}
            applyPatch={applyPatchWithAutoRestart}
            rollbackLastPatch={rollbackLastPatch}
            archivePatch={archivePatch}
            deletePatch={deletePatch}
            applyAllPending={applyAllPending}
            setSelectedPatch={setSelectedPatch}
            setPatchPreview={setPatchPreview}
          />
        )}
      </TabLayout>
      </div>

      {versionWatch.unpushedToast && (
        <div className="fixed bottom-24 left-5 z-50 w-80 rounded-xl border border-sky-500/50 bg-gray-900/95 backdrop-blur-md p-4 shadow-2xl space-y-3">
          <div className="flex items-start justify-between gap-2">
            <div className="text-sm font-bold text-sky-300">
              {t('toast.unpushed')} ({versionWatch.unpushedToast.count}) · {versionWatch.unpushedToast.head.slice(0, 7)}
            </div>
            <button type="button" onClick={versionWatch.dismissUnpushed} className="text-gray-500 hover:text-white text-sm leading-none">
              ✕
            </button>
          </div>
          <p className="text-xs text-gray-400">HEAD впереди origin/main — коммиты есть, пуша нет.</p>
          {versionWatch.pushResult && (
            <p className={`text-xs font-mono ${versionWatch.pushResult.success ? 'text-emerald-300' : 'text-red-300'}`}>
              {versionWatch.pushResult.success
                ? (versionWatch.pushResult.pushed ? `✓ ${t('shell.pushedOk')} (${versionWatch.pushResult.count})` : t('shell.nothingToPush'))
                : `✗ ${versionWatch.pushResult.error || t('shell.pushFailed')}`}
            </p>
          )}
          <div className="flex justify-end gap-2">
            <button type="button" onClick={versionWatch.dismissUnpushed} className="px-3 py-1.5 rounded-lg text-xs font-semibold bg-gray-800 border border-gray-700 text-gray-300 hover:border-gray-500">
              {t('toast.close')}
            </button>
            <button type="button" onClick={versionWatch.openUpdates} className="px-3 py-1.5 rounded-lg text-xs font-semibold bg-gray-800 border border-gray-700 text-gray-300 hover:border-gray-500">
              {t('toast.details')}
            </button>
            <button type="button" onClick={() => void versionWatch.doPushMain()} disabled={versionWatch.pushing} className="px-3 py-1.5 rounded-lg text-xs font-bold bg-sky-500/20 border border-sky-500/60 text-sky-300 hover:bg-sky-500/30 disabled:opacity-50">
              {versionWatch.pushing ? '…' : `↑ ${t('toast.pushMain')}`}
            </button>
          </div>
        </div>
      )}

      {versionWatch.prToast && (
        <div className="fixed right-5 z-50 w-80 rounded-xl border border-emerald-500/50 bg-gray-900/95 backdrop-blur-md p-4 shadow-2xl space-y-3" style={{ bottom: footerH + 24 + (versionWatch.toastVersion ? 190 : 0) }}>
          <div className="flex items-start justify-between gap-2">
            <div className={`text-sm font-bold ${versionWatch.prToast.checks === 'green' ? 'text-emerald-300' : versionWatch.prToast.checks === 'red' ? 'text-red-300' : 'text-amber-300'}`}>
              🔀 {versionWatch.prToast.checks === 'green' ? t('toast.prGreen') : versionWatch.prToast.checks === 'red' ? t('shell.prRed') : t('shell.prPending')} ·{' '}
              <a
                href={`https://github.com/dreamkinRU/drmAIcu/pull/${versionWatch.prToast.number}`}
                target="_blank"
                rel="noopener noreferrer"
                className="hover:underline"
              >#{versionWatch.prToast.number}</a>
            </div>
            <button type="button" onClick={versionWatch.dismissPr} className="text-gray-500 hover:text-white text-sm leading-none">
              ✕
            </button>
          </div>
          <p className="text-xs text-gray-400 font-mono truncate" title={versionWatch.prToast.title}>{versionWatch.prToast.title}</p>
          {versionWatch.mergeResult && (
            <p className={`text-xs font-mono break-all ${versionWatch.mergeResult.success ? 'text-emerald-300' : 'text-red-300'}`}>
              {versionWatch.mergeResult.success
                ? `✓ ${t('shell.mergedOk')} #${versionWatch.mergeResult.number} (${String(versionWatch.mergeResult.head || '').slice(0, 7)})`
                : `✗ ${mergePrError(versionWatch.mergeResult)}`}
            </p>
          )}
          {prMergeFailed && (
            <div role="alert" data-testid="pr-merge-failed-box" className="flex items-center justify-between gap-2 flex-wrap rounded-lg border border-amber-500/50 bg-amber-500/10 px-2.5 py-2">
              <span className="text-[11px] font-bold text-amber-300"><WarningIcon /> {t('shell.mergeFailed')}</span>
              <span className="flex items-center gap-1.5">
                <button type="button" data-testid="pr-merge-later" onClick={versionWatch.dismissPr} className="px-2.5 py-1 rounded-lg text-[11px] font-semibold bg-gray-800 border border-gray-700 text-gray-300 hover:border-gray-500">
                  {t('toast.close')}
                </button>
                <button type="button" data-testid="pr-merge-fix" onClick={() => { versionWatch.dismissPr(); setActiveTab('repositories'); }} className="px-2.5 py-1 rounded-lg text-[11px] font-bold bg-amber-500/20 border border-amber-500/60 text-amber-300 hover:bg-amber-500/30">
                  {t('toast.fix')}
                </button>
              </span>
            </div>
          )}
          <div className="flex justify-end gap-2">
            <button type="button" onClick={versionWatch.dismissPr} className="px-3 py-1.5 rounded-lg text-xs font-semibold bg-gray-800 border border-gray-700 text-gray-300 hover:border-gray-500">
              {t('toast.close')}
            </button>
            <button type="button" onClick={versionWatch.openUpdates} className="px-3 py-1.5 rounded-lg text-xs font-semibold bg-gray-800 border border-gray-700 text-gray-300 hover:border-gray-500">
              {t('toast.details')}
            </button>
            {prMergeFailed ? (
              <button type="button" data-testid="pr-merge-retry" onClick={() => void versionWatch.doMergePr(versionWatch.prToast!.number)} disabled={versionWatch.merging} className="px-3 py-1.5 rounded-lg text-xs font-bold bg-amber-500/20 border border-amber-500/60 text-amber-300 hover:bg-amber-500/30 disabled:opacity-50">
                {versionWatch.merging ? '…' : t('updates.retry')}
              </button>
            ) : (
              <button type="button" data-testid="pr-merge-btn" onClick={() => void versionWatch.doMergePr(versionWatch.prToast!.number)} disabled={versionWatch.merging || !canMergePr(versionWatch.prToast!.checks)} title={canMergePr(versionWatch.prToast!.checks) ? undefined : t('shell.prRed')} className="px-3 py-1.5 rounded-lg text-xs font-bold bg-emerald-500/20 border border-emerald-500/60 text-emerald-300 hover:bg-emerald-500/30 disabled:opacity-50">
                {versionWatch.merging ? '…' : `🔀 ${t('toast.mergePr')}`}
              </button>
            )}
          </div>
        </div>
      )}

      {versionWatch.toastVersion && (
        <UpdateAvailableToast watch={versionWatch} footerH={footerH} versionTag={versionTag} />
      )}

      <BuildToast />

      <SettingsModal open={settingsOpen} onClose={() => setSettingsOpen(false)} />

      {newPatchPopup && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 backdrop-blur-sm">
          <div className="w-full max-w-md rounded-xl border border-emerald-500/40 bg-gray-900 p-5 shadow-2xl space-y-4">
            <div className="flex items-center justify-between">
              <h3 className="text-sm font-bold text-emerald-400 uppercase tracking-wider">
                🔄 Обнаружен новый патч #{newPatchPopup.patch_id}
              </h3>
              <button
                type="button"
                onClick={() => setNewPatchPopup(null)}
                className="text-gray-400 hover:text-white text-sm px-2 py-1 rounded hover:bg-gray-800"
              >
                ✕
              </button>
            </div>
            <div className="space-y-1 text-sm">
              <div className="font-bold text-white truncate">{newPatchPopup.target_file}</div>
              {newPatchPopup.description && (
                <p className="text-gray-400 text-xs">{newPatchPopup.description}</p>
              )}
            </div>
            <div className="flex justify-end gap-2 pt-2">
              <button
                type="button"
                onClick={() => setNewPatchPopup(null)}
                disabled={applyingPatch}
                className="px-4 py-2 rounded-lg text-xs font-bold bg-gray-700 hover:bg-gray-600 text-gray-300 disabled:opacity-50"
              >
                Позже
              </button>
              <button
                type="button"
                disabled={applyingPatch}
                onClick={async () => {
                  const targetPatch = newPatchPopup;
                  returnTabRef.current = activeTab;
                  setNewPatchPopup(null);
                  await applyPatchWithAutoRestart(targetPatch);
                  if (returnTabRef.current) {
                    setActiveTab(returnTabRef.current);
                    returnTabRef.current = null;
                  }
                }}
                className="px-4 py-2 rounded-lg text-xs font-bold bg-gradient-to-r from-emerald-500 to-cyan-500 hover:from-emerald-600 hover:to-cyan-600 text-white disabled:opacity-50"
              >
                {applyingPatch ? '⏳ Применение...' : '✅ Применить'}
              </button>
            </div>
          </div>
        </div>
      )}

      {restarting && (
        <div className="fixed right-5 z-50 flex items-center gap-2.5 px-4 py-2.5 rounded-xl bg-orange-500/20 border border-orange-500/50 text-orange-300 text-sm font-bold shadow-2xl backdrop-blur-md animate-pulse" style={{ bottom: footerH + 8 }}>
          <span>🔄</span>
          <span>Выполняется перезагрузка панели...</span>
        </div>
      )}

      {restartError && (
        <div className="fixed right-5 z-50 px-4 py-2.5 rounded-xl bg-red-500/20 border border-red-500/50 text-red-300 text-sm font-bold shadow-2xl backdrop-blur-md" style={{ bottom: footerH + 8 }}>
          <span>✕</span> {restartError}
        </div>
      )}

      <Footer
        setActiveTab={setActiveTab}
        restarting={restarting}
        onRestart={handleRestart}
        logs={logs}
        selectedModel={selectedModel}
        patchStats={patchStats}
        agentsActive={activeAgentsCount}
        agentsTotal={agents.length}
        ollamaStatus={ollamaStatus}
      />
    </div>
  );
}
