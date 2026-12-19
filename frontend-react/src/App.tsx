import React, { useState, useEffect, useCallback, useRef } from 'react';
import type { TabId, Company, DocumentItem } from './types';
import { Sidebar } from './components/Sidebar';
import { Header } from './components/Header';
import { AuthModal } from './components/AuthModal';
import { DashboardTab } from './components/DashboardTab';
import { IngestTab } from './components/IngestTab';
import { DocumentsTab } from './components/DocumentsTab';
import { MetricsTab } from './components/MetricsTab';
import { SchedulerTab } from './components/SchedulerTab';
import { MarketIntelligenceTab } from './components/MarketIntelligenceTab';
import { RagTab } from './components/RagTab';
import { OrchestrationTab } from './components/OrchestrationTab';
import { PredictionsTab } from './components/PredictionsTab';
import { ScenariosTab } from './components/ScenariosTab';
import { RecommendationsTab } from './components/RecommendationsTab';
import { ExplainabilityTab } from './components/ExplainabilityTab';
import { ImpactTab } from './components/ImpactTab';
import { ChatTab } from './components/ChatTab';
import { PortfolioTab } from './components/PortfolioTab';
import { EvidenceAgentsTab } from './components/EvidenceAgentsTab';
import {
  fetchAuthStatus,
  fetchHealth,
  fetchCompanies,
  fetchDocuments,
  fetchSchedulerStatus,
  logoutUser,
  setOnUnauthorized,
} from './services/api';

export function App() {
  const [currentTab, setCurrentTab] = useState<TabId>('dashboard');
  const [selectedTicker, setSelectedTicker] = useState<string>('AAPL');
  const selectedTickerRef = useRef<string>('AAPL');
  const [companies, setCompanies] = useState<Company[]>([]);
  const [documents, setDocuments] = useState<DocumentItem[]>([]);
  const [apiHealthy, setApiHealthy] = useState<boolean>(false);
  const [schedulerActive, setSchedulerActive] = useState<boolean>(false);
  const [mobileNavOpen, setMobileNavOpen] = useState<boolean>(false);
  const [authChecked, setAuthChecked] = useState<boolean>(false);
  const [authRequired, setAuthRequired] = useState<boolean>(false);
  const [authenticated, setAuthenticated] = useState<boolean>(false);
  const [bootstrapAvailable, setBootstrapAvailable] = useState<boolean>(false);
  const [authUser, setAuthUser] = useState<{ username: string; role: string } | null>(null);

  useEffect(() => {
    selectedTickerRef.current = selectedTicker;
  }, [selectedTicker]);

  const refreshDashboardData = useCallback(async () => {
    const authRes = await fetchAuthStatus().catch(() => null);
    if (authRes) {
      setAuthRequired(Boolean(authRes.auth_required));
      setAuthenticated(Boolean(authRes.authenticated));
      setBootstrapAvailable(Boolean(authRes.bootstrap_available));
      setAuthUser(authRes.user ? { username: authRes.user.username, role: authRes.user.role } : null);
      setAuthChecked(true);
      if (authRes.auth_required && !authRes.authenticated) {
        setApiHealthy(true);
        return;
      }
    } else {
      setAuthChecked(true);
    }

    // Honest states only: if the backend is down, show that — never invent
    // companies, documents or a healthy API.
    const [hRes, cRes, dRes, sRes] = await Promise.all([
      fetchHealth().catch(() => null),
      fetchCompanies().catch(() => null),
      fetchDocuments().catch(() => null),
      fetchSchedulerStatus().catch(() => null),
    ]);
    setApiHealthy(hRes?.status === 'healthy');
    const companyList = Array.isArray(cRes) ? cRes : cRes?.companies || [];
    setCompanies(companyList);
    if (companyList.length > 0 && !companyList.some((c: Company) => c.ticker === selectedTickerRef.current)) {
      setSelectedTicker(companyList[0].ticker);
    }
    setDocuments(Array.isArray(dRes) ? dRes : dRes?.documents || []);
    setSchedulerActive(Boolean(sRes?.scheduler_active));
  }, []);

  useEffect(() => {
    let active = true;
    setOnUnauthorized(() => {
      setAuthenticated(false);
      setAuthUser(null);
      setAuthRequired(true);
    });
    const runFetch = () => {
      Promise.resolve(refreshDashboardData()).catch(() => {
        if (active) setAuthChecked(true);
      });
    };
    const initialTimer = window.setTimeout(runFetch, 0);
    const interval = setInterval(runFetch, 30000);
    return () => {
      active = false;
      window.clearTimeout(initialTimer);
      clearInterval(interval);
      setOnUnauthorized(null);
    };
  }, [refreshDashboardData]);

  const handleLogout = async () => {
    await logoutUser();
    setAuthenticated(false);
    setAuthUser(null);
    setCompanies([]);
    setDocuments([]);
    setCurrentTab('dashboard');
    refreshDashboardData();
  };

  if (!authChecked) {
    return (
      <div className="min-h-screen bg-[#eef2f7] flex items-center justify-center p-6">
        <div className="clay-card px-6 py-4 text-xs font-bold text-slate-600">
          Checking session status...
        </div>
      </div>
    );
  }

  if (authChecked && authRequired && !authenticated) {
    return (
      <AuthModal
        bootstrapAvailable={bootstrapAvailable}
        onAuthenticated={(u) => {
          setAuthUser({ username: u.username, role: u.role });
          setAuthenticated(true);
          setBootstrapAvailable(false);
          refreshDashboardData();
        }}
      />
    );
  }

  const availableTickers = companies.map((c) => c.ticker);
  if (!availableTickers.includes(selectedTicker)) {
    availableTickers.unshift(selectedTicker);
  }

  return (
    <div className="flex min-h-screen bg-[#eef2f7] text-slate-800 antialiased selection:bg-indigo-500 selection:text-white">
      {/* Claymorphic Sidebar Navigation */}
      <Sidebar
        currentTab={currentTab}
        onSelectTab={(tab) => {
          setCurrentTab(tab);
          setMobileNavOpen(false);
        }}
        apiHealthy={apiHealthy}
        mobileOpen={mobileNavOpen}
        onCloseMobile={() => setMobileNavOpen(false)}
      />

      {/* Main Execution Area */}
      <div className="flex-1 flex flex-col min-w-0 overflow-y-auto">
        <Header
          currentTab={currentTab}
          selectedTicker={selectedTicker}
          onTickerChange={setSelectedTicker}
          availableTickers={availableTickers}
          onQuickIngest={() => setCurrentTab('ingest')}
          onOpenMobileNav={() => setMobileNavOpen(true)}
          authUser={authUser}
          onLogout={authRequired ? handleLogout : undefined}
        />

        <main className="flex-1 pb-16">
          {currentTab === 'dashboard' && (
            <DashboardTab
              companies={companies}
              documents={documents}
              selectedTicker={selectedTicker}
              schedulerActive={schedulerActive}
              onNavigate={setCurrentTab}
            />
          )}

          {currentTab === 'ingest' && (
            <IngestTab
              companies={companies}
              onRefreshCompanies={refreshDashboardData}
            />
          )}

          {currentTab === 'documents' && (
            <DocumentsTab
              key={selectedTicker}
              documents={documents}
              selectedTicker={selectedTicker}
              onRefreshDocuments={refreshDashboardData}
            />
          )}

          {currentTab === 'metrics' && (
            <MetricsTab selectedTicker={selectedTicker} />
          )}

          {currentTab === 'scheduler' && (
            <SchedulerTab selectedTicker={selectedTicker} />
          )}

          {currentTab === 'market-intelligence' && (
            <MarketIntelligenceTab />
          )}

          {currentTab === 'rag' && (
            <RagTab key={selectedTicker} selectedTicker={selectedTicker} />
          )}

          {currentTab === 'orchestration' && (
            <OrchestrationTab key={selectedTicker} selectedTicker={selectedTicker} />
          )}

          {currentTab === 'predictions' && (
            <PredictionsTab key={selectedTicker} selectedTicker={selectedTicker} />
          )}

          {currentTab === 'scenarios' && (
            <ScenariosTab key={selectedTicker} selectedTicker={selectedTicker} />
          )}

          {currentTab === 'recommendations' && (
            <RecommendationsTab key={selectedTicker} selectedTicker={selectedTicker} />
          )}

          {currentTab === 'explainability' && (
            <ExplainabilityTab key={selectedTicker} selectedTicker={selectedTicker} />
          )}

          {currentTab === 'impact' && (
            <ImpactTab key={selectedTicker} selectedTicker={selectedTicker} />
          )}

          {currentTab === 'chat' && (
            <ChatTab key={selectedTicker} selectedTicker={selectedTicker} />
          )}

          {currentTab === 'evidence-agents' && (
            <EvidenceAgentsTab key={selectedTicker} selectedTicker={selectedTicker} />
          )}

          {currentTab === 'portfolio' && (
            <PortfolioTab key={selectedTicker} selectedTicker={selectedTicker} />
          )}
        </main>
      </div>
    </div>
  );
}

export default App;
