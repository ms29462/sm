import { useState, useEffect } from "react";
import { api } from "@/lib/api";
import { useNavigate } from "react-router-dom";
import LoadingSpinner from '@/components/ui/loading-spinner';

const ClubSubscriptionGate = ({ children }) => {
  const [status, setStatus] = useState(null);
  const [loading, setLoading] = useState(true);
  const navigate = useNavigate();

  useEffect(() => {
    api.getClubSubscriptionStatus()
      .then(res => setStatus(res.data))
      .catch(() => setStatus({ has_access: false }))
      .finally(() => setLoading(false));
  }, []);

  if (loading) return <LoadingSpinner />;

  if (!status?.is_approved) {
    return (
      <div className="p-4 md:p-8 flex flex-col items-center justify-center min-h-[60vh] text-center">
        <h1 className="text-2xl font-heading font-bold uppercase mb-3">Pending Admin Approval</h1>
        <p className="text-sm text-muted-foreground max-w-md">
          Your club is currently under review. Once approved by our team, you will be able to access this section.
        </p>
      </div>
    );
  }

  if (!status?.has_access) {
    return (
      <div className="p-4 md:p-8 flex flex-col items-center justify-center min-h-[60vh] text-center">
        <h1 className="text-2xl font-heading font-bold uppercase mb-3">Subscription Required</h1>
        <p className="text-sm text-muted-foreground max-w-md mb-6">
          Your club has been approved. Activate your subscription to unlock player search, scouting, and advanced features.
        </p>
        <button onClick={() => navigate("/club/subscribe")}
          className="bg-primary text-black font-bold rounded-sm px-6 py-3 text-sm hover:bg-primary/90 transition-colors">
          Activate Subscription
        </button>
      </div>
    );
  }

  return children;
};

export default ClubSubscriptionGate;