'use client'; // ssr: false solo está permitido en Client Components
import dynamic from 'next/dynamic';

// Deshabilita el Server-Side Rendering para este componente
const MapWithNoSSR = dynamic(() => import('./components/MapComponent'), {
  ssr: false
});

export default function Home() {
  return (
    <main>
      <h1 style={{ position: 'absolute', zIndex: 1000, color: 'white', padding: '10px' }}>
        A.R.E.S. - Visor Táctico
      </h1>
      <MapWithNoSSR />
    </main>
  );
}
