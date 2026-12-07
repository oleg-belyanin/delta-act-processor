export default function StatCard({ label, value, color = 'text-gray-100', large = false }) {
  return (
    <div className="bg-gray-900 border border-gray-800 rounded-xl p-5">
      <p className="text-sm text-gray-400">{label}</p>
      <p className={`${large ? 'text-3xl' : 'text-2xl'} font-bold mt-1 ${color}`}>{value}</p>
    </div>
  )
}
