using System.Configuration;
using Newtonsoft.Json;

namespace LegacyClassLibrary
{
    public class CustomerSerializer
    {
        public string Serialize(Customer customer)
        {
            var settings = new JsonSerializerSettings
            {
                Formatting = Formatting.Indented,
            };
            return JsonConvert.SerializeObject(customer, settings);
        }

        public string ReadDefaultRegion()
        {
            return ConfigurationManager.AppSettings["DefaultRegion"] ?? "unknown";
        }
    }

    public class Customer
    {
        public int Id { get; set; }
        public string Name { get; set; }
    }
}
