const LoadingSpinner = ({ size = "md", fullPage = false }) => {
  const sizeClass = { sm: "h-8", md: "h-12", lg: "h-16" }[size] || "h-12";
  return (
    <div className={`flex items-center justify-center ${fullPage ? "min-h-[60vh]" : "p-12"}`}>
      <img
        src="/logo.png"
        alt="Loading..."
        className={`${sizeClass} w-auto animate-spin`}
        style={{ animationDuration: "1.5s" }}
      />
    </div>
  );
};

export default LoadingSpinner;
