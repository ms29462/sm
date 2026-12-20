import { useEffect, useState, useMemo } from 'react';
import { MapContainer, TileLayer, Marker, Popup, useMap } from 'react-leaflet';
import { useNavigate } from 'react-router-dom';
import L from 'leaflet';
import 'leaflet/dist/leaflet.css';
import COUNTRY_COORDS from '@/data/countryCoordinates';
import { api } from '@/lib/api';
import { useTranslation } from 'react-i18next';

// Fix default marker icon broken by webpack
delete L.Icon.Default.prototype._getIconUrl;
L.Icon.Default.mergeOptions({
  iconRetinaUrl: 'https://cdnjs.cloudflare.com/ajax/libs/leaflet/1.9.4/images/marker-icon-2x.png',
  iconUrl: 'https://cdnjs.cloudflare.com/ajax/libs/leaflet/1.9.4/images/marker-icon.png',
  shadowUrl: 'https://cdnjs.cloudflare.com/ajax/libs/leaflet/1.9.4/images/marker-shadow.png',
});

const createPinIcon = (count) => L.divIcon({
  className: '',
  html: `
    <div style="
      background: #CCFF00;
      color: #000;
      font-weight: 800;
      font-size: ${count > 9 ? '11px' : '13px'};
      width: ${count > 1 ? '32px' : '24px'};
      height: ${count > 1 ? '32px' : '24px'};
      border-radius: 50%;
      display: flex;
      align-items: center;
      justify-content: center;
      border: 2px solid #000;
      box-shadow: 0 2px 8px rgba(0,0,0,0.5);
    ">${count > 1 ? count : '●'}</div>
  `,
  iconSize: [count > 1 ? 32 : 24, count > 1 ? 32 : 24],
  iconAnchor: [count > 1 ? 16 : 12, count > 1 ? 16 : 12],
});

const FitBounds = ({ groups }) => {
  const map = useMap();
  useEffect(() => {
    const coords = Object.values(groups).map(g => g.coords);
    if (coords.length > 0) {
      map.fitBounds(coords, { padding: [40, 40], maxZoom: 5 });
    }
  }, [groups]);
  return null;
};

const OpportunityMapView = ({ filters, appliedIds, onApply }) => {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const [allOpps, setAllOpps] = useState([]);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    setLoading(true);
    api.getOpportunities(1, 500, filters)
      .then(res => setAllOpps(res.data || []))
      .catch(() => {})
      .finally(() => setLoading(false));
  }, [filters.country, filters.position, filters.league]);

  // Group opportunities by country
  const groups = useMemo(() => {
    const g = {};
    allOpps.forEach(opp => {
      const country = opp.country || opp.club_country || 'Unknown';
      const coords = COUNTRY_COORDS[country];
      if (!coords) return;
      if (!g[country]) g[country] = { coords, opps: [] };
      g[country].opps.push(opp);
    });
    return g;
  }, [allOpps]);

  if (loading) {
    return (
      <div className="flex items-center justify-center h-[500px] text-primary font-heading text-xl">
        LOADING MAP...
      </div>
    );
  }

  return (
    <div className="rounded-sm overflow-hidden border border-border/50" style={{ height: '600px' }}>
      <style>{`.map-tiles-dark { filter: invert(100%) hue-rotate(180deg) brightness(90%) contrast(85%); }`}</style>
      <MapContainer
        center={[20, 10]}
        zoom={2}
        style={{ height: '100%', width: '100%', background: '#0d0d0d' }}
        scrollWheelZoom
      >
        <TileLayer
          url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png"
          attribution='&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'
          className="map-tiles-dark"
          maxZoom={19}
        />
        <FitBounds groups={groups} />

        {Object.entries(groups).map(([country, { coords, opps }]) => (
          <Marker key={country} position={coords} icon={createPinIcon(opps.length)}>
            <Popup
              minWidth={260}
              maxWidth={300}
              className="opp-map-popup"
            >
              <div style={{ fontFamily: 'sans-serif', maxHeight: '320px', overflowY: 'auto' }}>
                <p style={{ fontWeight: 800, fontSize: '13px', marginBottom: '10px', color: '#CCFF00', textTransform: 'uppercase', letterSpacing: '0.05em' }}>
                  {country} — {opps.length} {opps.length === 1 ? 'opportunity' : 'opportunities'}
                </p>
                {opps.map(opp => (
                  <div key={opp.id} style={{ marginBottom: '12px', paddingBottom: '12px', borderBottom: '1px solid #333' }}>
                    <p style={{ fontWeight: 700, fontSize: '12px', color: '#fff', margin: '0 0 3px' }}>
                      {opp.visibility === 'anonymous' ? 'Anonymous Club' : (opp.club_name || 'Club')}
                    </p>
                    <p style={{ color: '#aaa', fontSize: '11px', margin: '0 0 2px' }}>
                      {[opp.position, opp.league_level].filter(Boolean).join(' · ')}
                    </p>
                    {opp.salary_range && (
                      <p style={{ color: '#aaa', fontSize: '11px', margin: '0 0 6px' }}>{opp.salary_range}</p>
                    )}
                    {appliedIds?.has(opp.id) ? (
                      <span style={{ fontSize: '11px', color: '#CCFF00', fontWeight: 700 }}>✓ Applied</span>
                    ) : (
                      <button
                        onClick={() => window.open(`/player/opportunity/${opp.id}`, '_blank')}
                        style={{
                          background: '#CCFF00', color: '#000', border: 'none',
                          padding: '4px 10px', borderRadius: '3px', fontSize: '11px',
                          fontWeight: 700, cursor: 'pointer',
                        }}
                      >
                        View & Apply
                      </button>
                    )}
                  </div>
                ))}
              </div>
            </Popup>
          </Marker>
        ))}
      </MapContainer>
    </div>
  );
};

export default OpportunityMapView;
