import { useEffect, type ComponentType } from 'react';
import { Sprite } from './components/Sprite';
import { Shell } from './components/Shell';
import { Toast } from './components/ui';
import { useRoute, type View } from './lib/router';
import { useUi } from './store/uiStore';
import { Landing } from './features/landing/Landing';
import { ProjectsPage } from './features/projects/ProjectsPage';
import { DrawingRegistration } from './features/register/DrawingRegistration';
import { RegisterPage } from './features/register/RegisterPage';
import { LayersPage } from './features/layers/LayersPage';
import { ReviewPage } from './features/review/ReviewPage';
import { PipeLinkPage } from './features/link/PipeLinkPage';
import { ValuesPage } from './features/values/ValuesPage';
import { SummaryPage } from './features/summary/SummaryPage';
import { PipeTablePage } from './features/table/PipeTablePage';
import { ComparePage } from './features/compare/ComparePage';
import { ExportsPage } from './features/exports/ExportsPage';
import { AccountPage } from './features/auth/AccountPage';

const PAGES: Record<View, ComponentType> = {
  projects: ProjectsPage, register: RegisterPage, layers: LayersPage, summary: SummaryPage, review: ReviewPage, values: ValuesPage, link: PipeLinkPage, table: PipeTablePage, compare: ComparePage, exports: ExportsPage, account: AccountPage,
};

export default function App() {
  const route = useRoute();
  useEffect(() => {
    document.body.style.overflow = route.view ? 'hidden' : '';
  }, [route.view]);
  const addressedProject = route.view ? route.projectId : null;
  useEffect(() => {
    const { currentProjectId, setProject } = useUi.getState();
    if (addressedProject && addressedProject !== currentProjectId) setProject(addressedProject);
  }, [addressedProject]);
  const registration = route.view === 'register' && (!route.projectId || import.meta.env.VITE_API_MODE === 'real');
  const Page = registration ? DrawingRegistration : route.view ? PAGES[route.view] : null;
  return (
    <>
      <Sprite />
      {route.view && Page ? (
        <Shell view={route.view} loadProject={!registration && route.view !== 'account'}>
          <Page key={registration ? route.projectId ?? 'new' : undefined} />
        </Shell>
      ) : (
        <Landing section={route.section} />
      )}
      <Toast />
    </>
  );
}
