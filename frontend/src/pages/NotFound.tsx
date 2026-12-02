import { Link } from "react-router-dom";
import { EmptyState } from "@/components/ui/primitives";
export default function NotFound() {
  return <EmptyState title="This page does not exist" action={<Link to="/" className="text-sm text-brand underline underline-offset-2">Back to the overview</Link>}>The link may be out of date.</EmptyState>;
}
