import { InfinityLoader } from "@/components/ui/loader-13";

export default function InfinityLoaderDemo() {
  return (
    <div className="flex min-h-[250px] w-full items-center justify-center bg-background p-4">
      <InfinityLoader size={200} className="[&>svg>path:last-child]:stroke-primary" />
    </div>
  );
}
