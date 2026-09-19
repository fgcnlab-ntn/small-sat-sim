function config = loadScenarioConfig(configFile)
% Read shared generation settings. Relative data paths use the config folder.
if nargin == 0
    configFile = fullfile(fileparts(mfilename('fullpath')), 'scenario_config.json');
end
configFile = char(configFile);
[found, info] = fileattrib(configFile);
if ~found
    error('loadScenarioConfig:NotFound', 'Config file not found: %s', configFile);
end
configDir = fileparts(info.Name);
config = jsondecode(fileread(info.Name));

config.startTime = datetime(config.simulation.start_utc, ...
    'InputFormat', 'yyyy-MM-dd''T''HH:mm:ss', 'TimeZone', 'UTC');
config.stopTime = datetime(config.simulation.stop_utc, ...
    'InputFormat', 'yyyy-MM-dd''T''HH:mm:ss', 'TimeZone', 'UTC');
if isnat(config.startTime) || isnat(config.stopTime) || config.stopTime <= config.startTime
    error('loadScenarioConfig:TimeRange', 'stop_utc must be after start_utc.');
end

sat = config.satellite;
gs = config.ground_station;
validateattributes(sat.altitude_km, {'numeric'}, {'scalar', 'real', 'finite', 'positive'});
validateattributes(sat.inclination_deg, {'numeric'}, {'scalar', 'real', 'finite', '>=', 0, '<=', 180});
validateattributes(sat.orbital_planes, {'numeric'}, {'scalar', 'finite', 'integer', 'positive'});
validateattributes(sat.total_satellites, {'numeric'}, {'scalar', 'finite', 'integer', 'positive'});
if mod(sat.total_satellites, sat.orbital_planes) ~= 0
    error('loadScenarioConfig:SatelliteCount', 'total_satellites must be divisible by orbital_planes.');
end
validateattributes(sat.phasing, {'numeric'}, ...
    {'scalar', 'finite', 'integer', '>=', 0, '<', sat.orbital_planes});
if ~any(strcmp(sat.constellation_type, {'WalkerDelta', 'WalkerStar'}))
    error('loadScenarioConfig:ConstellationType', 'constellation_type must be WalkerDelta or WalkerStar.');
end
validateattributes(sat.enable_viewer, {'logical'}, {'scalar'});
validateattributes(sat.fast_mode, {'logical'}, {'scalar'});
validateattributes(sat.sample_seconds, {'numeric'}, {'scalar', 'finite', 'integer', 'positive'});
validateattributes(gs.sample_seconds, {'numeric'}, {'scalar', 'finite', 'integer', 'positive'});
duration = seconds(config.stopTime - config.startTime);
if mod(duration, sat.sample_seconds) ~= 0 || mod(duration, gs.sample_seconds) ~= 0
    error('loadScenarioConfig:Sampling', 'Simulation duration must be divisible by both sample intervals.');
end

config.satellite.output_file = resolvePath(configDir, sat.output_file);
config.ground_station.input_file = resolvePath(configDir, gs.input_file);
config.ground_station.output_file = resolvePath(configDir, gs.output_file);
paths = {config.satellite.output_file, config.ground_station.output_file, ...
    config.ground_station.input_file, info.Name};
if numel(unique(paths)) ~= numel(paths)
    error('loadScenarioConfig:Paths', 'Input, output, and config files must have distinct paths.');
end
end

function result = resolvePath(configDir, value)
validateattributes(value, {'char', 'string'}, {'nonempty'});
value = char(value);
if startsWith(value, '/') || startsWith(value, '\') || ~isempty(regexp(value, '^[A-Za-z]:[\\/]', 'once'))
    result = value;
else
    result = fullfile(configDir, value);
end
end
