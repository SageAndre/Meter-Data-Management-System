import { lazy, Suspense, type ReactNode } from "react";
import { BrowserRouter, Navigate, Route, Routes, useLocation } from "react-router-dom";
import { SessionProvider, useSession } from "./auth/session";
import { Loading } from "./components/ui";
import { ChooseOrganization } from "./screens/ChooseOrganization";
import { Home } from "./screens/Home";
import { DecoderPane, DecoderVersionPane, Decoders, NewDecoder } from "./screens/Decoders";
import { ExceptionDetailPane, Exceptions, ExceptionTypes } from "./screens/Exceptions";
import { Consumption, ConsumptionPane, Readings } from "./screens/Consumption";
import { NewSupply, StockMetersScreen, StockPlaces, Supplies, SupplyPane } from "./screens/Stock";
import { FieldJobPane, FieldJobs, NewFieldJob } from "./screens/FieldJobs";
import { GatewayPane, Gateways } from "./screens/Gateways";
import { ReportingProfiles } from "./screens/ReportingProfiles";
import { IdentityProviders } from "./screens/IdentityProviders";
import { ImportPane, Imports, UploadImport } from "./screens/Imports";
import { Integrations } from "./screens/Integrations";
import { MessageDetail } from "./screens/MessageDetail";
import { Messages } from "./screens/Messages";
import { MeterProfile } from "./screens/MeterProfile";
import { ClientDetail, ClientMeterProfile, Clients, NewClient } from "./screens/Clients";
import { LoadSiteList } from "./screens/SiteList";
import { Meters, RegisterMeter } from "./screens/Meters";
import { SearchPage } from "./screens/Search";
import { SiteLayout } from "./screens/SiteLayout";
import { UtilityFigures } from "./screens/UtilityFigures";
import { Shell } from "./screens/Shell";
import { SignIn } from "./screens/SignIn";
import { Uploads } from "./screens/Uploads";
import { Users } from "./screens/Users";

// The map library loads only with the map.
const MapScreen = lazy(() => import("./screens/MapScreen"));

function RequireSession({ children }: { children: ReactNode }) {
  const { me, loading } = useSession();
  const location = useLocation();
  if (loading) return <div className="centered"><Loading /></div>;
  if (!me) return <Navigate to={`/signin?return_to=${encodeURIComponent(location.pathname + location.search)}`} replace />;
  return <>{children}</>;
}

export function AppRoutes() {
  return (
    <Routes>
      <Route path="/signin" element={<SignIn />} />
      <Route path="/choose-organization" element={<ChooseOrganization />} />
      <Route element={<RequireSession><Shell /></RequireSession>}>
        <Route index element={<Home />} />
        <Route path="map" element={<Suspense fallback={<Loading />}><MapScreen /></Suspense>} />
        <Route path="meters" element={<Meters />}>
          <Route path="new" element={<RegisterMeter />} />
        </Route>
        <Route path="uploads" element={<Uploads />} />
        {/* A meter has the whole page to itself (its portal), from the register and from its customer. */}
        <Route path="meters/:id" element={<MeterProfile />} />
        <Route path="clients/:id/meters/:meterId" element={<ClientMeterProfile />} />
        <Route path="messages" element={<Messages />}>
          <Route path=":id" element={<MessageDetail />} />
        </Route>
        <Route path="integrations/imports" element={<Imports />}>
          <Route path="new" element={<UploadImport />} />
          <Route path=":id" element={<ImportPane />} />
        </Route>
        <Route path="integrations/*" element={<Integrations />} />
        <Route path="clients/:id/load" element={<LoadSiteList />} />
        <Route path="clients" element={<Clients />}>
          <Route path="new" element={<NewClient />} />
          <Route path=":id" element={<ClientDetail />} />
          <Route path=":id/sites/:siteId" element={<SiteLayout />} />
          <Route path=":id/sites/:siteId/points/:pointId" element={<UtilityFigures />} />
        </Route>
        <Route path="stock/meters" element={<StockMetersScreen />} />
        <Route path="stock/supplies" element={<Supplies />}>
          <Route path="new" element={<NewSupply />} />
          <Route path=":id" element={<SupplyPane />} />
        </Route>
        <Route path="stock/places" element={<StockPlaces />} />
        <Route path="field-jobs" element={<FieldJobs />}>
          <Route path="new" element={<NewFieldJob />} />
          <Route path=":id" element={<FieldJobPane />} />
        </Route>
        <Route path="consumption" element={<Consumption />}>
          <Route path=":id" element={<ConsumptionPane />} />
        </Route>
        <Route path="readings" element={<Readings />} />
        <Route path="exceptions" element={<Exceptions />}>
          <Route path=":id" element={<ExceptionDetailPane />} />
        </Route>
        <Route path="gateways" element={<Gateways />}>
          <Route path=":ref" element={<GatewayPane />} />
        </Route>
        <Route path="decoders" element={<Decoders />}>
          <Route path="new" element={<NewDecoder />} />
          <Route path=":id" element={<DecoderPane />} />
          <Route path=":id/versions/:vid" element={<DecoderVersionPane />} />
        </Route>
        <Route path="search" element={<SearchPage />} />
        <Route path="users" element={<Users />} />
        <Route path="settings/sign-in" element={<IdentityProviders />} />
        <Route path="settings/reporting" element={<ReportingProfiles />} />
        <Route path="settings/exceptions" element={<ExceptionTypes />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Route>
    </Routes>
  );
}

export function App() {
  return (
    <BrowserRouter>
      <SessionProvider>
        <AppRoutes />
      </SessionProvider>
    </BrowserRouter>
  );
}
