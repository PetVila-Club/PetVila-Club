import { lazy, Suspense } from 'react';
import { BrowserRouter, Navigate, Route, Routes, useLocation, useParams } from 'react-router-dom';
import { Layout } from './components/Layout';
import { QrLanding } from './components/CampaignInvite';
import { RequireAuth } from './components/common';
import { MarketingTracker } from './components/MarketingTracker';
import { SiteMetrics } from './components/SiteMetrics';
import { AuthProvider } from './lib/auth';
import { CartProvider } from './lib/cart';
import { ConfirmEmail, CreatePassword, ForgotPassword, Login, Register, ResetPassword } from './pages/Auth';
import PaymentReturn from './pages/PaymentReturn';
import Cart from './pages/Cart';
import Checkout from './pages/Checkout';
import StoreHome from './pages/StoreHome';
import About from './pages/About';
import OrderConfirmation from './pages/OrderConfirmation';
import Plans from './pages/Plans';
import ProductPage from './pages/ProductPage';
import { Help, NotFound, Privacy, SimulatedPayment, Terms } from './pages/Static';
import Store from './pages/Store';
import Promotions from './pages/Promotions';
import SubscribePlan from './pages/SubscribePlan';
import SubscriptionConfirmation from './pages/SubscriptionConfirmation';
import { Addresses, Orders, Payments, Profile, Support } from './pages/vila/Account';
import { Mural, MyPhotos } from './pages/vila/Community';
import Deliveries from './pages/vila/Deliveries';
import Dogs from './pages/vila/Dogs';
import Overview from './pages/vila/Overview';
import Subscriptions from './pages/vila/Subscriptions';
import VilaLayout from './pages/vila/VilaLayout';

const AdminApp = lazy(() => import('./admin/AdminApp'));

const guard = (el: React.ReactNode) => <RequireAuth>{el}</RequireAuth>;

export default function App() {
  return (
    <AuthProvider>
      <CartProvider>
        <BrowserRouter>
          <SiteMetrics />
          <MarketingTracker />
          <Routes>
            <Route path="admin/*" element={<Suspense fallback={null}><AdminApp /></Suspense>} />
            <Route path="q/:code" element={<QrLanding />} />
            <Route element={<Layout />}>
              {/* A loja é a entrada do site (23/12/2026). /store segue valendo: links antigos e o redirecionamento de store.petvilaclub.com.br. */}
              <Route index element={<StoreHome />} />
              <Route path="store" element={<KeepQuery to="/" />} />
              <Route path="club" element={<Plans />} />
              <Route path="sobre" element={<About />} />
              {/* /planos virou /club (PDR pré-lançamento): links antigos, e-mails e QR Codes continuam valendo. */}
              <Route path="planos" element={<KeepQuery to="/club" />} />
              <Route path="loja" element={<Store />} />
              <Route path="loja/:slug" element={<ProductPage />} />
              <Route path="promocoes" element={<Promotions />} />
              <Route path="carrinho" element={<Cart />} />
              <Route path="checkout" element={<Checkout />} />
              <Route path="pedido/:id" element={guard(<OrderConfirmation />)} />
              <Route path="assinar/:code" element={<SubscribePlan />} />
              {/* Ração recorrente agora é escolhida ao pôr no carrinho: links antigos levam à página do produto. */}
              <Route path="assinar-racao/:slug/:skuId" element={<LegacyFoodRedirect />} />
              <Route path="assinatura/confirmada" element={guard(<SubscriptionConfirmation />)} />
              <Route path="pagamento-simulado/:id" element={<SimulatedPayment />} />
              <Route path="pagamento/concluido" element={guard(<PaymentReturn />)} />
              <Route path="criar-senha" element={<CreatePassword />} />
              <Route path="entrar" element={<Login />} />
              <Route path="cadastro" element={<Register />} />
              <Route path="esqueci-senha" element={<ForgotPassword />} />
              <Route path="confirmar-email" element={<ConfirmEmail />} />
              <Route path="redefinir-senha" element={<ResetPassword />} />
              <Route path="ajuda" element={<Help />} />
              <Route path="privacidade" element={<Privacy />} />
              <Route path="termos" element={<Terms />} />
              <Route path="minha-vila" element={guard(<VilaLayout />)}>
                <Route index element={<Overview />} />
                <Route path="caes" element={<Dogs />} />
                <Route path="mural" element={<Mural />} />
                <Route path="fotos" element={<MyPhotos />} />
                <Route path="assinaturas" element={<Subscriptions />} />
                <Route path="entregas" element={<Deliveries />} />
                <Route path="pedidos" element={<Orders />} />
                <Route path="pagamentos" element={<Payments />} />
                <Route path="enderecos" element={<Addresses />} />
                <Route path="dados" element={<Profile />} />
                <Route path="atendimento" element={<Support />} />
              </Route>
              <Route path="*" element={<NotFound />} />
            </Route>
          </Routes>
        </BrowserRouter>
      </CartProvider>
    </AuthProvider>
  );
}

function LegacyFoodRedirect() {
  const { slug } = useParams();
  return <Navigate to={`/loja/${slug}`} replace />;
}

/** Redireciona mantendo parâmetros (UTMs, ?plano=) e âncora. */
function KeepQuery({ to }: { to: string }) {
  const { search, hash } = useLocation();
  return <Navigate to={`${to}${search}${hash}`} replace />;
}
