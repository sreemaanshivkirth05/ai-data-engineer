import { Component, lazy, Suspense, type ErrorInfo, type ReactNode } from "react";
import { Route, Routes } from "react-router-dom";
import { AppShell } from "@/components/layout/AppShell";
import { Skeleton, Alert, Button } from "@/components/ui/primitives";

const Overview = lazy(() => import("@/pages/Overview"));
const Datasets = lazy(() => import("@/pages/Datasets"));
const Cleaner = lazy(() => import("@/pages/Cleaner"));
const Jobs = lazy(() => import("@/pages/Jobs"));
const Analyst = lazy(() => import("@/pages/Analyst"));
const Architect = lazy(() => import("@/pages/Architect"));
const Reports = lazy(() => import("@/pages/Reports"));
const NotFound = lazy(() => import("@/pages/NotFound"));

class Boundary extends Component<{ children: ReactNode }, { error: Error | null }> {
  state = { error: null as Error | null };
  static getDerivedStateFromError(error: Error) { return { error }; }
  componentDidCatch(error: Error, info: ErrorInfo) { console.error(error, info.componentStack); }
  render() {
    if (!this.state.error) return this.props.children;
    return (
      <div className="space-y-4">
        <Alert tone="bad" title="This page hit an unexpected error">{this.state.error.message}</Alert>
        <Button onClick={() => this.setState({ error: null })}>Try again</Button>
      </div>
    );
  }
}

export default function App() {
  return (
    <Routes>
      <Route element={<AppShell />}>
        <Route path="*" element={
          <Boundary>
            <Suspense fallback={<Skeleton className="h-64 w-full" />}>
              <Routes>
                <Route index element={<Overview />} />
                <Route path="datasets" element={<Datasets />} />
                <Route path="cleaner" element={<Cleaner />} />
                <Route path="jobs" element={<Jobs />} />
                <Route path="analyst" element={<Analyst />} />
                <Route path="architect" element={<Architect />} />
                <Route path="reports" element={<Reports />} />
                <Route path="*" element={<NotFound />} />
              </Routes>
            </Suspense>
          </Boundary>
        } />
      </Route>
    </Routes>
  );
}
