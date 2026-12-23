const LoadingSpinner = ({ size = "md", fullPage = false }) => {
  const sizeClass = { sm: "h-16", md: "h-24", lg: "h-32" }[size] || "h-24";
  return (
    <div className={`flex flex-col items-center justify-center gap-4 w-full ${fullPage ? "min-h-screen" : "min-h-[60vh]"}`}>
      <img
        src="/blanc_blason@3x.png"
        alt="Loading..."
        className={`${sizeClass} w-auto animate-spin`}
        style={{ animationDuration: "3s" }}
      />
      <p className="text-sm font-bold text-muted-foreground tracking-widest uppercase">Loading...</p>
    </div>
  );
};

export default LoadingSpinner;
