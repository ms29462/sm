import { useState, useEffect } from "react";
import { api } from "@/lib/api";
import PremiumUpgrade from "@/components/player/PremiumUpgrade";
import { Eye, Heart, Target, TrendingUp } from "lucide-react";
import { useTranslation } from "react-i18next";
import LoadingSpinner from '@/components/ui/loading-spinner';

const StatCard = ({ icon: Icon, label, value, accent }) => (
  <div className="bg-card border border-border/50 rounded-sm p-5">
    <div className="flex items-center justify-between mb-2">
      <p className="text-xs font-bold uppercase tracking-widest text-muted-foreground">{label}</p>
      <Icon className={`w-4 h-4 ${accent || "text-primary"}`} />
    </div>
    <p className="text-3xl font-heading font-bold">{value}</p>
  </div>
);

const PlayerAnalytics = () => {
  const { t } = useTranslation();
  const [isPremium, setIsPremium] = useState(null);
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    api.getMyPermissions()
      .then(res => setIsPremium(res.data.status === "premium"))
      .catch(() => setIsPremium(false));
  }, []);

  useEffect(() => {
    if (isPremium) {
      api.getPlayerAnalytics()
        .then(res => setData(res.data))
        .catch(() => {})
        .finally(() => setLoading(false));
    } else if (isPremium === false) {
      setLoading(false);
    }
  }, [isPremium]);

  if (isPremium === null || loading) {
    return <LoadingSpinner />;
  }

  if (!isPremium) {
    return (
      <div className="p-4 md:p-8 flex items-center justify-center min-h-[60vh]">
        <PremiumUpgrade />
      </div>
    );
  }

  const maxDayViews = data?.views_by_day ? Math.max(...Object.values(data.views_by_day), 1) : 1;
  const sortedDays = data?.views_by_day ? Object.entries(data.views_by_day).sort((a, b) => a[0].localeCompare(b[0])) : [];

  return (
    <div className="p-4 md:p-8">
      <div className="mb-6">
        <h1 className="text-2xl md:text-3xl font-heading font-bold uppercase mb-1 flex items-center gap-2">
          <TrendingUp className="w-6 h-6 text-primary" /> {t('analytics.title')}
        </h1>
        <p className="text-muted-foreground text-sm">{t('analytics.subtitle')}</p>
      </div>

      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3 mb-6">
        <StatCard icon={Eye} label={t('analytics.total_views')} value={data?.total_views ?? 0} />
        <StatCard icon={Eye} label={t('analytics.views_30')} value={data?.views_last_30_days ?? 0} accent="text-blue-400" />
        <StatCard icon={Heart} label={t('analytics.favorited')} value={data?.favorites_count ?? 0} accent="text-red-400" />
        <StatCard icon={Target} label={t('analytics.matching')} value={data?.matching_opportunities ?? 0} accent="text-green-400" />
      </div>

      <div className="bg-card border border-border/50 rounded-sm p-5">
        <p className="text-xs font-bold uppercase tracking-widests text-muted-foreground mb-4">{t('analytics.views_chart')}</p>
        {sortedDays.length === 0 ? (
          <p className="text-sm text-muted-foreground">{t('analytics.no_views')}</p>
        ) : (
          <div className="flex items-end gap-1 h-32">
            {sortedDays.map(([day, count]) => (
              <div key={day} className="flex-1 flex flex-col items-center gap-1 group relative">
                <div
                  className="w-full bg-primary/30 hover:bg-primary/50 rounded-sm transition-colors"
                  style={{ height: `${Math.max((count / maxDayViews) * 100, 4)}%` }}
                  title={`${day}: ${count} view${count !== 1 ? "s" : ""}`}
                />
              </div>
            ))}
          </div>
        )}
      </div>

      {data?.viewer_breakdown && Object.keys(data.viewer_breakdown).length > 0 && (
        <div className="bg-card border border-border/50 rounded-sm p-5">
          <p className="text-xs font-bold uppercase tracking-widest text-muted-foreground mb-4">{t('analytics.who_viewed')}</p>
          <div className="space-y-3">
            {Object.entries(data.viewer_breakdown)
              .sort((a, b) => b[1] - a[1])
              .map(([level, count]) => {
                const maxCount = Math.max(...Object.values(data.viewer_breakdown));
                return (
                  <div key={level}>
                    <div className="flex justify-between text-sm mb-1">
                      <span className="text-white font-medium">{level}</span>
                      <span className="text-muted-foreground">{count} view{count !== 1 ? "s" : ""}</span>
                    </div>
                    <div className="h-2 bg-white/10 rounded-full overflow-hidden">
                      <div className="h-full bg-primary rounded-full transition-all"
                        style={{ width: `${(count / maxCount) * 100}%` }} />
                    </div>
                  </div>
                );
              })}
          </div>
        </div>
      )}

      {data?.playing_level && (
        <div className="mt-6 bg-card border border-border/50 rounded-sm p-5">
          <p className="text-xs font-bold uppercase tracking-widest text-muted-foreground mb-2">{t('analytics.your_level')}</p>
          <p className="text-lg font-heading font-bold text-primary">{data.playing_level}</p>
          <p className="text-xs text-muted-foreground mt-1">This is the level organizations see when browsing your profile</p>
        </div>
      )}

      <div className="mt-6 bg-card border border-border/50 rounded-sm p-5">
        <p className="text-xs font-bold uppercase tracking-widest text-muted-foreground mb-2">{t('analytics.completion')}</p>
        <div className="h-2 bg-white/10 rounded-full overflow-hidden">
          <div className="h-full bg-primary rounded-full transition-all" style={{ width: `${data?.profile_completion ?? 0}%` }} />
        </div>
        <p className="text-sm text-muted-foreground mt-2">{data?.profile_completion ?? 0}% complete</p>
      </div>
    </div>
  );
};

export default PlayerAnalytics;