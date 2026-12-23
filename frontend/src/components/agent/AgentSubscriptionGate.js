import { useState, useEffect } from "react";
import { api } from "@/lib/api";
import { useNavigate } from "react-router-dom";
import { useTranslation } from 'react-i18next';
import LoadingSpinner from '@/components/ui/loading-spinner';

const AgentSubscriptionGate = ({ children }) => {
  const { t } = useTranslation();
  const [status, setStatus] = useState(null);
  const [loading, setLoading] = useState(true);
  const navigate = useNavigate();

  useEffect(() => {
    api.getAgentSubscriptionStatus()
      .then(res => setStatus(res.data))
      .catch(() => setStatus({ has_access: false }))
      .finally(() => setLoading(false));
  }, []);

  if (loading) return <LoadingSpinner />;

  if (!status?.has_access) {
    return (
      <div className="p-4 md:p-8 flex flex-col items-center justify-center min-h-[60vh] text-center">
        <h1 className="text-2xl font-heading font-bold uppercase mb-3">{t('agent.subscription_required')}</h1>
        <p className="text-sm text-muted-foreground max-w-md mb-6">
          {t('agent.subscription_required_desc')}
        </p>
        <button onClick={() => navigate("/agent/subscribe")}
          className="bg-primary text-black font-bold rounded-sm px-6 py-3 text-sm hover:bg-primary/90 transition-colors">
          {t('agent.btn_activate')}
        </button>
      </div>
    );
  }

  return children;
};

export default AgentSubscriptionGate;