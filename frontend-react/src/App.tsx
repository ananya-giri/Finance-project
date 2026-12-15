import React, { useState, useEffect } from 'react';
import type { TabId, Company, DocumentItem } from './types';
import { Sidebar } from './components/Sidebar';
import { Header } from './components/Header';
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
import { fetchHealth, fetchCompanies, fetchDocuments, fetchSchedulerStatus } from './services/api';

export function App() {
  const [currentTab, setCurrentTab] = useState<TabId>('dashboard');
  const [selectedTicker, setSelectedTicker] = useState<string>('AAPL');
  const [companies, setCompanies] = useState<Company[]>([]);
  const [documents, setDocuments] = useState<DocumentItem[]>([]);
  const [apiHealthy, setApiHealthy] = useState<boolean>(false);
  const [schedulerActive, setSchedulerActive] = useState<boolean>(false);

  const loadInitialData = async () => {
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
    if (companyList.length > 0 && !companyList.some((c: Company) => c.ticker === selectedTicker)) {
      setSelectedTicker(companyList[0].ticker);
    }
    setDocuments(Array.isArray(dRes) ? dRes : dRes?.documents || []);
    setSchedulerActive(Boolean(sRes?.scheduler_active));
  };

  useEffect(() => {
    loadInitialData();
    const interval = setInterval(loadInitialData, 30000);
    return () => clearInterval(interval);
  }, []);

  const availableTickers = companies.map((c) => c.ticker);
  if (!availableTickers.includes(selectedTicker)) {
    availableTickers.unshift(selectedTicker);
  }

  return (
    <div className="flex min-h-screen bg-[#eef2f7] text-slate-800 antialiased selection:bg-indigo-500 selection:text-white">
      {/* Claymorphic Sidebar Navigation */}
      <Sidebar
        currentTab={currentTab}
        onSelectTab={setCurrentTab}
        apiHealthy={apiHealthy}
      />

      {/* Main Execution Area */}
      <div className="flex-1 flex flex-col min-w-0 overflow-y-auto">
        <Header
          currentTab={currentTab}
          selectedTicker={selectedTicker}
          onTickerChange={setSelectedTicker}
          availableTickers={availableTickers}
          onQuickIngest={() => setCurrentTab('ingest')}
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
              onRefreshCompanies={loadInitialData}
            />
          )}

          {currentTab === 'documents' && (
            <DocumentsTab
              documents={documents}
              selectedTicker={selectedTicker}
              onRefreshDocuments={loadInitialData}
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
            <RagTab selectedTicker={selectedTicker} />
          )}

          {currentTab === 'orchestration' && (
            <OrchestrationTab selectedTicker={selectedTicker} />
          )}

          {currentTab === 'predictions' && (
            <PredictionsTab selectedTicker={selectedTicker} />
          )}

          {currentTab === 'scenarios' && (
            <ScenariosTab selectedTicker={selectedTicker} />
          )}

          {currentTab === 'recommendations' && (
            <RecommendationsTab selectedTicker={selectedTicker} />
          )}

          {currentTab === 'explainability' && (
            <ExplainabilityTab selectedTicker={selectedTicker} />
          )}

          {currentTab === 'impact' && (
            <ImpactTab selectedTicker={selectedTicker} />
          )}

          {currentTab === 'chat' && (
            <ChatTab selectedTicker={selectedTicker} />
          )}

          {currentTab === 'evidence-agents' && (
            <EvidenceAgentsTab selectedTicker={selectedTicker} />
          )}

          {currentTab === 'portfolio' && (
            <PortfolioTab selectedTicker={selectedTicker} />
          )}
        </main>
      </div>
    </div>
  );
}

export default App;
