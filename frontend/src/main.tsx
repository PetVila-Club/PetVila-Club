import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import App from './App';
import { applyHostRules } from './lib/hosts';
import './styles/global.css';
import './styles/ui.css';
// Por último: o visual Vila (o mesmo da home) sobrepõe os estilos base das páginas e componentes.
import './styles/vila.css';

applyHostRules();

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
