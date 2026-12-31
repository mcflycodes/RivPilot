#include "pose.h"

namespace {
#define DIM 18
#define EDIM 18
#define MEDIM 18
typedef void (*Hfun)(double *, double *, double *);
const static double MAHA_THRESH_4 = 7.814727903251177;
const static double MAHA_THRESH_10 = 7.814727903251177;
const static double MAHA_THRESH_13 = 7.814727903251177;
const static double MAHA_THRESH_14 = 7.814727903251177;

/******************************************************************************
 *                      Code generated with SymPy 1.14.0                      *
 *                                                                            *
 *              See http://www.sympy.org/ for more information.               *
 *                                                                            *
 *                         This file is part of 'ekf'                         *
 ******************************************************************************/
void err_fun(double *nom_x, double *delta_x, double *out_2753667128402495259) {
   out_2753667128402495259[0] = delta_x[0] + nom_x[0];
   out_2753667128402495259[1] = delta_x[1] + nom_x[1];
   out_2753667128402495259[2] = delta_x[2] + nom_x[2];
   out_2753667128402495259[3] = delta_x[3] + nom_x[3];
   out_2753667128402495259[4] = delta_x[4] + nom_x[4];
   out_2753667128402495259[5] = delta_x[5] + nom_x[5];
   out_2753667128402495259[6] = delta_x[6] + nom_x[6];
   out_2753667128402495259[7] = delta_x[7] + nom_x[7];
   out_2753667128402495259[8] = delta_x[8] + nom_x[8];
   out_2753667128402495259[9] = delta_x[9] + nom_x[9];
   out_2753667128402495259[10] = delta_x[10] + nom_x[10];
   out_2753667128402495259[11] = delta_x[11] + nom_x[11];
   out_2753667128402495259[12] = delta_x[12] + nom_x[12];
   out_2753667128402495259[13] = delta_x[13] + nom_x[13];
   out_2753667128402495259[14] = delta_x[14] + nom_x[14];
   out_2753667128402495259[15] = delta_x[15] + nom_x[15];
   out_2753667128402495259[16] = delta_x[16] + nom_x[16];
   out_2753667128402495259[17] = delta_x[17] + nom_x[17];
}
void inv_err_fun(double *nom_x, double *true_x, double *out_2625188165668825557) {
   out_2625188165668825557[0] = -nom_x[0] + true_x[0];
   out_2625188165668825557[1] = -nom_x[1] + true_x[1];
   out_2625188165668825557[2] = -nom_x[2] + true_x[2];
   out_2625188165668825557[3] = -nom_x[3] + true_x[3];
   out_2625188165668825557[4] = -nom_x[4] + true_x[4];
   out_2625188165668825557[5] = -nom_x[5] + true_x[5];
   out_2625188165668825557[6] = -nom_x[6] + true_x[6];
   out_2625188165668825557[7] = -nom_x[7] + true_x[7];
   out_2625188165668825557[8] = -nom_x[8] + true_x[8];
   out_2625188165668825557[9] = -nom_x[9] + true_x[9];
   out_2625188165668825557[10] = -nom_x[10] + true_x[10];
   out_2625188165668825557[11] = -nom_x[11] + true_x[11];
   out_2625188165668825557[12] = -nom_x[12] + true_x[12];
   out_2625188165668825557[13] = -nom_x[13] + true_x[13];
   out_2625188165668825557[14] = -nom_x[14] + true_x[14];
   out_2625188165668825557[15] = -nom_x[15] + true_x[15];
   out_2625188165668825557[16] = -nom_x[16] + true_x[16];
   out_2625188165668825557[17] = -nom_x[17] + true_x[17];
}
void H_mod_fun(double *state, double *out_6790463842423667340) {
   out_6790463842423667340[0] = 1.0;
   out_6790463842423667340[1] = 0.0;
   out_6790463842423667340[2] = 0.0;
   out_6790463842423667340[3] = 0.0;
   out_6790463842423667340[4] = 0.0;
   out_6790463842423667340[5] = 0.0;
   out_6790463842423667340[6] = 0.0;
   out_6790463842423667340[7] = 0.0;
   out_6790463842423667340[8] = 0.0;
   out_6790463842423667340[9] = 0.0;
   out_6790463842423667340[10] = 0.0;
   out_6790463842423667340[11] = 0.0;
   out_6790463842423667340[12] = 0.0;
   out_6790463842423667340[13] = 0.0;
   out_6790463842423667340[14] = 0.0;
   out_6790463842423667340[15] = 0.0;
   out_6790463842423667340[16] = 0.0;
   out_6790463842423667340[17] = 0.0;
   out_6790463842423667340[18] = 0.0;
   out_6790463842423667340[19] = 1.0;
   out_6790463842423667340[20] = 0.0;
   out_6790463842423667340[21] = 0.0;
   out_6790463842423667340[22] = 0.0;
   out_6790463842423667340[23] = 0.0;
   out_6790463842423667340[24] = 0.0;
   out_6790463842423667340[25] = 0.0;
   out_6790463842423667340[26] = 0.0;
   out_6790463842423667340[27] = 0.0;
   out_6790463842423667340[28] = 0.0;
   out_6790463842423667340[29] = 0.0;
   out_6790463842423667340[30] = 0.0;
   out_6790463842423667340[31] = 0.0;
   out_6790463842423667340[32] = 0.0;
   out_6790463842423667340[33] = 0.0;
   out_6790463842423667340[34] = 0.0;
   out_6790463842423667340[35] = 0.0;
   out_6790463842423667340[36] = 0.0;
   out_6790463842423667340[37] = 0.0;
   out_6790463842423667340[38] = 1.0;
   out_6790463842423667340[39] = 0.0;
   out_6790463842423667340[40] = 0.0;
   out_6790463842423667340[41] = 0.0;
   out_6790463842423667340[42] = 0.0;
   out_6790463842423667340[43] = 0.0;
   out_6790463842423667340[44] = 0.0;
   out_6790463842423667340[45] = 0.0;
   out_6790463842423667340[46] = 0.0;
   out_6790463842423667340[47] = 0.0;
   out_6790463842423667340[48] = 0.0;
   out_6790463842423667340[49] = 0.0;
   out_6790463842423667340[50] = 0.0;
   out_6790463842423667340[51] = 0.0;
   out_6790463842423667340[52] = 0.0;
   out_6790463842423667340[53] = 0.0;
   out_6790463842423667340[54] = 0.0;
   out_6790463842423667340[55] = 0.0;
   out_6790463842423667340[56] = 0.0;
   out_6790463842423667340[57] = 1.0;
   out_6790463842423667340[58] = 0.0;
   out_6790463842423667340[59] = 0.0;
   out_6790463842423667340[60] = 0.0;
   out_6790463842423667340[61] = 0.0;
   out_6790463842423667340[62] = 0.0;
   out_6790463842423667340[63] = 0.0;
   out_6790463842423667340[64] = 0.0;
   out_6790463842423667340[65] = 0.0;
   out_6790463842423667340[66] = 0.0;
   out_6790463842423667340[67] = 0.0;
   out_6790463842423667340[68] = 0.0;
   out_6790463842423667340[69] = 0.0;
   out_6790463842423667340[70] = 0.0;
   out_6790463842423667340[71] = 0.0;
   out_6790463842423667340[72] = 0.0;
   out_6790463842423667340[73] = 0.0;
   out_6790463842423667340[74] = 0.0;
   out_6790463842423667340[75] = 0.0;
   out_6790463842423667340[76] = 1.0;
   out_6790463842423667340[77] = 0.0;
   out_6790463842423667340[78] = 0.0;
   out_6790463842423667340[79] = 0.0;
   out_6790463842423667340[80] = 0.0;
   out_6790463842423667340[81] = 0.0;
   out_6790463842423667340[82] = 0.0;
   out_6790463842423667340[83] = 0.0;
   out_6790463842423667340[84] = 0.0;
   out_6790463842423667340[85] = 0.0;
   out_6790463842423667340[86] = 0.0;
   out_6790463842423667340[87] = 0.0;
   out_6790463842423667340[88] = 0.0;
   out_6790463842423667340[89] = 0.0;
   out_6790463842423667340[90] = 0.0;
   out_6790463842423667340[91] = 0.0;
   out_6790463842423667340[92] = 0.0;
   out_6790463842423667340[93] = 0.0;
   out_6790463842423667340[94] = 0.0;
   out_6790463842423667340[95] = 1.0;
   out_6790463842423667340[96] = 0.0;
   out_6790463842423667340[97] = 0.0;
   out_6790463842423667340[98] = 0.0;
   out_6790463842423667340[99] = 0.0;
   out_6790463842423667340[100] = 0.0;
   out_6790463842423667340[101] = 0.0;
   out_6790463842423667340[102] = 0.0;
   out_6790463842423667340[103] = 0.0;
   out_6790463842423667340[104] = 0.0;
   out_6790463842423667340[105] = 0.0;
   out_6790463842423667340[106] = 0.0;
   out_6790463842423667340[107] = 0.0;
   out_6790463842423667340[108] = 0.0;
   out_6790463842423667340[109] = 0.0;
   out_6790463842423667340[110] = 0.0;
   out_6790463842423667340[111] = 0.0;
   out_6790463842423667340[112] = 0.0;
   out_6790463842423667340[113] = 0.0;
   out_6790463842423667340[114] = 1.0;
   out_6790463842423667340[115] = 0.0;
   out_6790463842423667340[116] = 0.0;
   out_6790463842423667340[117] = 0.0;
   out_6790463842423667340[118] = 0.0;
   out_6790463842423667340[119] = 0.0;
   out_6790463842423667340[120] = 0.0;
   out_6790463842423667340[121] = 0.0;
   out_6790463842423667340[122] = 0.0;
   out_6790463842423667340[123] = 0.0;
   out_6790463842423667340[124] = 0.0;
   out_6790463842423667340[125] = 0.0;
   out_6790463842423667340[126] = 0.0;
   out_6790463842423667340[127] = 0.0;
   out_6790463842423667340[128] = 0.0;
   out_6790463842423667340[129] = 0.0;
   out_6790463842423667340[130] = 0.0;
   out_6790463842423667340[131] = 0.0;
   out_6790463842423667340[132] = 0.0;
   out_6790463842423667340[133] = 1.0;
   out_6790463842423667340[134] = 0.0;
   out_6790463842423667340[135] = 0.0;
   out_6790463842423667340[136] = 0.0;
   out_6790463842423667340[137] = 0.0;
   out_6790463842423667340[138] = 0.0;
   out_6790463842423667340[139] = 0.0;
   out_6790463842423667340[140] = 0.0;
   out_6790463842423667340[141] = 0.0;
   out_6790463842423667340[142] = 0.0;
   out_6790463842423667340[143] = 0.0;
   out_6790463842423667340[144] = 0.0;
   out_6790463842423667340[145] = 0.0;
   out_6790463842423667340[146] = 0.0;
   out_6790463842423667340[147] = 0.0;
   out_6790463842423667340[148] = 0.0;
   out_6790463842423667340[149] = 0.0;
   out_6790463842423667340[150] = 0.0;
   out_6790463842423667340[151] = 0.0;
   out_6790463842423667340[152] = 1.0;
   out_6790463842423667340[153] = 0.0;
   out_6790463842423667340[154] = 0.0;
   out_6790463842423667340[155] = 0.0;
   out_6790463842423667340[156] = 0.0;
   out_6790463842423667340[157] = 0.0;
   out_6790463842423667340[158] = 0.0;
   out_6790463842423667340[159] = 0.0;
   out_6790463842423667340[160] = 0.0;
   out_6790463842423667340[161] = 0.0;
   out_6790463842423667340[162] = 0.0;
   out_6790463842423667340[163] = 0.0;
   out_6790463842423667340[164] = 0.0;
   out_6790463842423667340[165] = 0.0;
   out_6790463842423667340[166] = 0.0;
   out_6790463842423667340[167] = 0.0;
   out_6790463842423667340[168] = 0.0;
   out_6790463842423667340[169] = 0.0;
   out_6790463842423667340[170] = 0.0;
   out_6790463842423667340[171] = 1.0;
   out_6790463842423667340[172] = 0.0;
   out_6790463842423667340[173] = 0.0;
   out_6790463842423667340[174] = 0.0;
   out_6790463842423667340[175] = 0.0;
   out_6790463842423667340[176] = 0.0;
   out_6790463842423667340[177] = 0.0;
   out_6790463842423667340[178] = 0.0;
   out_6790463842423667340[179] = 0.0;
   out_6790463842423667340[180] = 0.0;
   out_6790463842423667340[181] = 0.0;
   out_6790463842423667340[182] = 0.0;
   out_6790463842423667340[183] = 0.0;
   out_6790463842423667340[184] = 0.0;
   out_6790463842423667340[185] = 0.0;
   out_6790463842423667340[186] = 0.0;
   out_6790463842423667340[187] = 0.0;
   out_6790463842423667340[188] = 0.0;
   out_6790463842423667340[189] = 0.0;
   out_6790463842423667340[190] = 1.0;
   out_6790463842423667340[191] = 0.0;
   out_6790463842423667340[192] = 0.0;
   out_6790463842423667340[193] = 0.0;
   out_6790463842423667340[194] = 0.0;
   out_6790463842423667340[195] = 0.0;
   out_6790463842423667340[196] = 0.0;
   out_6790463842423667340[197] = 0.0;
   out_6790463842423667340[198] = 0.0;
   out_6790463842423667340[199] = 0.0;
   out_6790463842423667340[200] = 0.0;
   out_6790463842423667340[201] = 0.0;
   out_6790463842423667340[202] = 0.0;
   out_6790463842423667340[203] = 0.0;
   out_6790463842423667340[204] = 0.0;
   out_6790463842423667340[205] = 0.0;
   out_6790463842423667340[206] = 0.0;
   out_6790463842423667340[207] = 0.0;
   out_6790463842423667340[208] = 0.0;
   out_6790463842423667340[209] = 1.0;
   out_6790463842423667340[210] = 0.0;
   out_6790463842423667340[211] = 0.0;
   out_6790463842423667340[212] = 0.0;
   out_6790463842423667340[213] = 0.0;
   out_6790463842423667340[214] = 0.0;
   out_6790463842423667340[215] = 0.0;
   out_6790463842423667340[216] = 0.0;
   out_6790463842423667340[217] = 0.0;
   out_6790463842423667340[218] = 0.0;
   out_6790463842423667340[219] = 0.0;
   out_6790463842423667340[220] = 0.0;
   out_6790463842423667340[221] = 0.0;
   out_6790463842423667340[222] = 0.0;
   out_6790463842423667340[223] = 0.0;
   out_6790463842423667340[224] = 0.0;
   out_6790463842423667340[225] = 0.0;
   out_6790463842423667340[226] = 0.0;
   out_6790463842423667340[227] = 0.0;
   out_6790463842423667340[228] = 1.0;
   out_6790463842423667340[229] = 0.0;
   out_6790463842423667340[230] = 0.0;
   out_6790463842423667340[231] = 0.0;
   out_6790463842423667340[232] = 0.0;
   out_6790463842423667340[233] = 0.0;
   out_6790463842423667340[234] = 0.0;
   out_6790463842423667340[235] = 0.0;
   out_6790463842423667340[236] = 0.0;
   out_6790463842423667340[237] = 0.0;
   out_6790463842423667340[238] = 0.0;
   out_6790463842423667340[239] = 0.0;
   out_6790463842423667340[240] = 0.0;
   out_6790463842423667340[241] = 0.0;
   out_6790463842423667340[242] = 0.0;
   out_6790463842423667340[243] = 0.0;
   out_6790463842423667340[244] = 0.0;
   out_6790463842423667340[245] = 0.0;
   out_6790463842423667340[246] = 0.0;
   out_6790463842423667340[247] = 1.0;
   out_6790463842423667340[248] = 0.0;
   out_6790463842423667340[249] = 0.0;
   out_6790463842423667340[250] = 0.0;
   out_6790463842423667340[251] = 0.0;
   out_6790463842423667340[252] = 0.0;
   out_6790463842423667340[253] = 0.0;
   out_6790463842423667340[254] = 0.0;
   out_6790463842423667340[255] = 0.0;
   out_6790463842423667340[256] = 0.0;
   out_6790463842423667340[257] = 0.0;
   out_6790463842423667340[258] = 0.0;
   out_6790463842423667340[259] = 0.0;
   out_6790463842423667340[260] = 0.0;
   out_6790463842423667340[261] = 0.0;
   out_6790463842423667340[262] = 0.0;
   out_6790463842423667340[263] = 0.0;
   out_6790463842423667340[264] = 0.0;
   out_6790463842423667340[265] = 0.0;
   out_6790463842423667340[266] = 1.0;
   out_6790463842423667340[267] = 0.0;
   out_6790463842423667340[268] = 0.0;
   out_6790463842423667340[269] = 0.0;
   out_6790463842423667340[270] = 0.0;
   out_6790463842423667340[271] = 0.0;
   out_6790463842423667340[272] = 0.0;
   out_6790463842423667340[273] = 0.0;
   out_6790463842423667340[274] = 0.0;
   out_6790463842423667340[275] = 0.0;
   out_6790463842423667340[276] = 0.0;
   out_6790463842423667340[277] = 0.0;
   out_6790463842423667340[278] = 0.0;
   out_6790463842423667340[279] = 0.0;
   out_6790463842423667340[280] = 0.0;
   out_6790463842423667340[281] = 0.0;
   out_6790463842423667340[282] = 0.0;
   out_6790463842423667340[283] = 0.0;
   out_6790463842423667340[284] = 0.0;
   out_6790463842423667340[285] = 1.0;
   out_6790463842423667340[286] = 0.0;
   out_6790463842423667340[287] = 0.0;
   out_6790463842423667340[288] = 0.0;
   out_6790463842423667340[289] = 0.0;
   out_6790463842423667340[290] = 0.0;
   out_6790463842423667340[291] = 0.0;
   out_6790463842423667340[292] = 0.0;
   out_6790463842423667340[293] = 0.0;
   out_6790463842423667340[294] = 0.0;
   out_6790463842423667340[295] = 0.0;
   out_6790463842423667340[296] = 0.0;
   out_6790463842423667340[297] = 0.0;
   out_6790463842423667340[298] = 0.0;
   out_6790463842423667340[299] = 0.0;
   out_6790463842423667340[300] = 0.0;
   out_6790463842423667340[301] = 0.0;
   out_6790463842423667340[302] = 0.0;
   out_6790463842423667340[303] = 0.0;
   out_6790463842423667340[304] = 1.0;
   out_6790463842423667340[305] = 0.0;
   out_6790463842423667340[306] = 0.0;
   out_6790463842423667340[307] = 0.0;
   out_6790463842423667340[308] = 0.0;
   out_6790463842423667340[309] = 0.0;
   out_6790463842423667340[310] = 0.0;
   out_6790463842423667340[311] = 0.0;
   out_6790463842423667340[312] = 0.0;
   out_6790463842423667340[313] = 0.0;
   out_6790463842423667340[314] = 0.0;
   out_6790463842423667340[315] = 0.0;
   out_6790463842423667340[316] = 0.0;
   out_6790463842423667340[317] = 0.0;
   out_6790463842423667340[318] = 0.0;
   out_6790463842423667340[319] = 0.0;
   out_6790463842423667340[320] = 0.0;
   out_6790463842423667340[321] = 0.0;
   out_6790463842423667340[322] = 0.0;
   out_6790463842423667340[323] = 1.0;
}
void f_fun(double *state, double dt, double *out_3776048085992384559) {
   out_3776048085992384559[0] = atan2((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), -(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]));
   out_3776048085992384559[1] = asin(sin(dt*state[7])*cos(state[0])*cos(state[1]) - sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1]) + sin(state[1])*cos(dt*state[7])*cos(dt*state[8]));
   out_3776048085992384559[2] = atan2(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), -(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]));
   out_3776048085992384559[3] = dt*state[12] + state[3];
   out_3776048085992384559[4] = dt*state[13] + state[4];
   out_3776048085992384559[5] = dt*state[14] + state[5];
   out_3776048085992384559[6] = state[6];
   out_3776048085992384559[7] = state[7];
   out_3776048085992384559[8] = state[8];
   out_3776048085992384559[9] = state[9];
   out_3776048085992384559[10] = state[10];
   out_3776048085992384559[11] = state[11];
   out_3776048085992384559[12] = state[12];
   out_3776048085992384559[13] = state[13];
   out_3776048085992384559[14] = state[14];
   out_3776048085992384559[15] = state[15];
   out_3776048085992384559[16] = state[16];
   out_3776048085992384559[17] = state[17];
}
void F_fun(double *state, double dt, double *out_8300016174823923922) {
   out_8300016174823923922[0] = ((-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*cos(state[0])*cos(state[1]) - sin(state[0])*cos(dt*state[6])*cos(dt*state[7])*cos(state[1]))*(-(sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) - sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2)) + ((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*cos(state[0])*cos(state[1]) - sin(dt*state[6])*sin(state[0])*cos(dt*state[7])*cos(state[1]))*(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2));
   out_8300016174823923922[1] = ((-sin(dt*state[6])*sin(dt*state[8]) - sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*cos(state[1]) - (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*sin(state[1]) - sin(state[1])*cos(dt*state[6])*cos(dt*state[7])*cos(state[0]))*(-(sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) - sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2)) + (-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))*(-(sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*sin(state[1]) + (-sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) + sin(dt*state[8])*cos(dt*state[6]))*cos(state[1]) - sin(dt*state[6])*sin(state[1])*cos(dt*state[7])*cos(state[0]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2));
   out_8300016174823923922[2] = 0;
   out_8300016174823923922[3] = 0;
   out_8300016174823923922[4] = 0;
   out_8300016174823923922[5] = 0;
   out_8300016174823923922[6] = (-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))*(dt*cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]) + (-dt*sin(dt*state[6])*sin(dt*state[8]) - dt*sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-dt*sin(dt*state[6])*cos(dt*state[8]) + dt*sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2)) + (-(sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) - sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))*(-dt*sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]) + (-dt*sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) - dt*cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (dt*sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - dt*sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2));
   out_8300016174823923922[7] = (-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))*(-dt*sin(dt*state[6])*sin(dt*state[7])*cos(state[0])*cos(state[1]) + dt*sin(dt*state[6])*sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1]) - dt*sin(dt*state[6])*sin(state[1])*cos(dt*state[7])*cos(dt*state[8]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2)) + (-(sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) - sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))*(-dt*sin(dt*state[7])*cos(dt*state[6])*cos(state[0])*cos(state[1]) + dt*sin(dt*state[8])*sin(state[0])*cos(dt*state[6])*cos(dt*state[7])*cos(state[1]) - dt*sin(state[1])*cos(dt*state[6])*cos(dt*state[7])*cos(dt*state[8]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2));
   out_8300016174823923922[8] = ((dt*sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + dt*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (dt*sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - dt*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]))*(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2)) + ((dt*sin(dt*state[6])*sin(dt*state[8]) + dt*sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (-dt*sin(dt*state[6])*cos(dt*state[8]) + dt*sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]))*(-(sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) - sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2));
   out_8300016174823923922[9] = 0;
   out_8300016174823923922[10] = 0;
   out_8300016174823923922[11] = 0;
   out_8300016174823923922[12] = 0;
   out_8300016174823923922[13] = 0;
   out_8300016174823923922[14] = 0;
   out_8300016174823923922[15] = 0;
   out_8300016174823923922[16] = 0;
   out_8300016174823923922[17] = 0;
   out_8300016174823923922[18] = (-sin(dt*state[7])*sin(state[0])*cos(state[1]) - sin(dt*state[8])*cos(dt*state[7])*cos(state[0])*cos(state[1]))/sqrt(1 - pow(sin(dt*state[7])*cos(state[0])*cos(state[1]) - sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1]) + sin(state[1])*cos(dt*state[7])*cos(dt*state[8]), 2));
   out_8300016174823923922[19] = (-sin(dt*state[7])*sin(state[1])*cos(state[0]) + sin(dt*state[8])*sin(state[0])*sin(state[1])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))/sqrt(1 - pow(sin(dt*state[7])*cos(state[0])*cos(state[1]) - sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1]) + sin(state[1])*cos(dt*state[7])*cos(dt*state[8]), 2));
   out_8300016174823923922[20] = 0;
   out_8300016174823923922[21] = 0;
   out_8300016174823923922[22] = 0;
   out_8300016174823923922[23] = 0;
   out_8300016174823923922[24] = 0;
   out_8300016174823923922[25] = (dt*sin(dt*state[7])*sin(dt*state[8])*sin(state[0])*cos(state[1]) - dt*sin(dt*state[7])*sin(state[1])*cos(dt*state[8]) + dt*cos(dt*state[7])*cos(state[0])*cos(state[1]))/sqrt(1 - pow(sin(dt*state[7])*cos(state[0])*cos(state[1]) - sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1]) + sin(state[1])*cos(dt*state[7])*cos(dt*state[8]), 2));
   out_8300016174823923922[26] = (-dt*sin(dt*state[8])*sin(state[1])*cos(dt*state[7]) - dt*sin(state[0])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))/sqrt(1 - pow(sin(dt*state[7])*cos(state[0])*cos(state[1]) - sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1]) + sin(state[1])*cos(dt*state[7])*cos(dt*state[8]), 2));
   out_8300016174823923922[27] = 0;
   out_8300016174823923922[28] = 0;
   out_8300016174823923922[29] = 0;
   out_8300016174823923922[30] = 0;
   out_8300016174823923922[31] = 0;
   out_8300016174823923922[32] = 0;
   out_8300016174823923922[33] = 0;
   out_8300016174823923922[34] = 0;
   out_8300016174823923922[35] = 0;
   out_8300016174823923922[36] = ((sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[7]))*((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) - (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) - sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2)) + ((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[7]))*(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2));
   out_8300016174823923922[37] = (-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))*(-sin(dt*state[7])*sin(state[2])*cos(state[0])*cos(state[1]) + sin(dt*state[8])*sin(state[0])*sin(state[2])*cos(dt*state[7])*cos(state[1]) - sin(state[1])*sin(state[2])*cos(dt*state[7])*cos(dt*state[8]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2)) + ((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) - (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) - sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))*(-sin(dt*state[7])*cos(state[0])*cos(state[1])*cos(state[2]) + sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1])*cos(state[2]) - sin(state[1])*cos(dt*state[7])*cos(dt*state[8])*cos(state[2]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2));
   out_8300016174823923922[38] = ((-sin(state[0])*sin(state[2]) - sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))*(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2)) + ((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (-sin(state[0])*sin(state[1])*sin(state[2]) - cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) - sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))*((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) - (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) - sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2));
   out_8300016174823923922[39] = 0;
   out_8300016174823923922[40] = 0;
   out_8300016174823923922[41] = 0;
   out_8300016174823923922[42] = 0;
   out_8300016174823923922[43] = (-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))*(dt*(sin(state[0])*cos(state[2]) - sin(state[1])*sin(state[2])*cos(state[0]))*cos(dt*state[7]) - dt*(sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[7])*sin(dt*state[8]) - dt*sin(dt*state[7])*sin(state[2])*cos(dt*state[8])*cos(state[1]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2)) + ((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) - (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) - sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))*(dt*(-sin(state[0])*sin(state[2]) - sin(state[1])*cos(state[0])*cos(state[2]))*cos(dt*state[7]) - dt*(sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[7])*sin(dt*state[8]) - dt*sin(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2));
   out_8300016174823923922[44] = (dt*(sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*cos(dt*state[7])*cos(dt*state[8]) - dt*sin(dt*state[8])*sin(state[2])*cos(dt*state[7])*cos(state[1]))*(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2)) + (dt*(sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*cos(dt*state[7])*cos(dt*state[8]) - dt*sin(dt*state[8])*cos(dt*state[7])*cos(state[1])*cos(state[2]))*((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) - (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) - sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2));
   out_8300016174823923922[45] = 0;
   out_8300016174823923922[46] = 0;
   out_8300016174823923922[47] = 0;
   out_8300016174823923922[48] = 0;
   out_8300016174823923922[49] = 0;
   out_8300016174823923922[50] = 0;
   out_8300016174823923922[51] = 0;
   out_8300016174823923922[52] = 0;
   out_8300016174823923922[53] = 0;
   out_8300016174823923922[54] = 0;
   out_8300016174823923922[55] = 0;
   out_8300016174823923922[56] = 0;
   out_8300016174823923922[57] = 1;
   out_8300016174823923922[58] = 0;
   out_8300016174823923922[59] = 0;
   out_8300016174823923922[60] = 0;
   out_8300016174823923922[61] = 0;
   out_8300016174823923922[62] = 0;
   out_8300016174823923922[63] = 0;
   out_8300016174823923922[64] = 0;
   out_8300016174823923922[65] = 0;
   out_8300016174823923922[66] = dt;
   out_8300016174823923922[67] = 0;
   out_8300016174823923922[68] = 0;
   out_8300016174823923922[69] = 0;
   out_8300016174823923922[70] = 0;
   out_8300016174823923922[71] = 0;
   out_8300016174823923922[72] = 0;
   out_8300016174823923922[73] = 0;
   out_8300016174823923922[74] = 0;
   out_8300016174823923922[75] = 0;
   out_8300016174823923922[76] = 1;
   out_8300016174823923922[77] = 0;
   out_8300016174823923922[78] = 0;
   out_8300016174823923922[79] = 0;
   out_8300016174823923922[80] = 0;
   out_8300016174823923922[81] = 0;
   out_8300016174823923922[82] = 0;
   out_8300016174823923922[83] = 0;
   out_8300016174823923922[84] = 0;
   out_8300016174823923922[85] = dt;
   out_8300016174823923922[86] = 0;
   out_8300016174823923922[87] = 0;
   out_8300016174823923922[88] = 0;
   out_8300016174823923922[89] = 0;
   out_8300016174823923922[90] = 0;
   out_8300016174823923922[91] = 0;
   out_8300016174823923922[92] = 0;
   out_8300016174823923922[93] = 0;
   out_8300016174823923922[94] = 0;
   out_8300016174823923922[95] = 1;
   out_8300016174823923922[96] = 0;
   out_8300016174823923922[97] = 0;
   out_8300016174823923922[98] = 0;
   out_8300016174823923922[99] = 0;
   out_8300016174823923922[100] = 0;
   out_8300016174823923922[101] = 0;
   out_8300016174823923922[102] = 0;
   out_8300016174823923922[103] = 0;
   out_8300016174823923922[104] = dt;
   out_8300016174823923922[105] = 0;
   out_8300016174823923922[106] = 0;
   out_8300016174823923922[107] = 0;
   out_8300016174823923922[108] = 0;
   out_8300016174823923922[109] = 0;
   out_8300016174823923922[110] = 0;
   out_8300016174823923922[111] = 0;
   out_8300016174823923922[112] = 0;
   out_8300016174823923922[113] = 0;
   out_8300016174823923922[114] = 1;
   out_8300016174823923922[115] = 0;
   out_8300016174823923922[116] = 0;
   out_8300016174823923922[117] = 0;
   out_8300016174823923922[118] = 0;
   out_8300016174823923922[119] = 0;
   out_8300016174823923922[120] = 0;
   out_8300016174823923922[121] = 0;
   out_8300016174823923922[122] = 0;
   out_8300016174823923922[123] = 0;
   out_8300016174823923922[124] = 0;
   out_8300016174823923922[125] = 0;
   out_8300016174823923922[126] = 0;
   out_8300016174823923922[127] = 0;
   out_8300016174823923922[128] = 0;
   out_8300016174823923922[129] = 0;
   out_8300016174823923922[130] = 0;
   out_8300016174823923922[131] = 0;
   out_8300016174823923922[132] = 0;
   out_8300016174823923922[133] = 1;
   out_8300016174823923922[134] = 0;
   out_8300016174823923922[135] = 0;
   out_8300016174823923922[136] = 0;
   out_8300016174823923922[137] = 0;
   out_8300016174823923922[138] = 0;
   out_8300016174823923922[139] = 0;
   out_8300016174823923922[140] = 0;
   out_8300016174823923922[141] = 0;
   out_8300016174823923922[142] = 0;
   out_8300016174823923922[143] = 0;
   out_8300016174823923922[144] = 0;
   out_8300016174823923922[145] = 0;
   out_8300016174823923922[146] = 0;
   out_8300016174823923922[147] = 0;
   out_8300016174823923922[148] = 0;
   out_8300016174823923922[149] = 0;
   out_8300016174823923922[150] = 0;
   out_8300016174823923922[151] = 0;
   out_8300016174823923922[152] = 1;
   out_8300016174823923922[153] = 0;
   out_8300016174823923922[154] = 0;
   out_8300016174823923922[155] = 0;
   out_8300016174823923922[156] = 0;
   out_8300016174823923922[157] = 0;
   out_8300016174823923922[158] = 0;
   out_8300016174823923922[159] = 0;
   out_8300016174823923922[160] = 0;
   out_8300016174823923922[161] = 0;
   out_8300016174823923922[162] = 0;
   out_8300016174823923922[163] = 0;
   out_8300016174823923922[164] = 0;
   out_8300016174823923922[165] = 0;
   out_8300016174823923922[166] = 0;
   out_8300016174823923922[167] = 0;
   out_8300016174823923922[168] = 0;
   out_8300016174823923922[169] = 0;
   out_8300016174823923922[170] = 0;
   out_8300016174823923922[171] = 1;
   out_8300016174823923922[172] = 0;
   out_8300016174823923922[173] = 0;
   out_8300016174823923922[174] = 0;
   out_8300016174823923922[175] = 0;
   out_8300016174823923922[176] = 0;
   out_8300016174823923922[177] = 0;
   out_8300016174823923922[178] = 0;
   out_8300016174823923922[179] = 0;
   out_8300016174823923922[180] = 0;
   out_8300016174823923922[181] = 0;
   out_8300016174823923922[182] = 0;
   out_8300016174823923922[183] = 0;
   out_8300016174823923922[184] = 0;
   out_8300016174823923922[185] = 0;
   out_8300016174823923922[186] = 0;
   out_8300016174823923922[187] = 0;
   out_8300016174823923922[188] = 0;
   out_8300016174823923922[189] = 0;
   out_8300016174823923922[190] = 1;
   out_8300016174823923922[191] = 0;
   out_8300016174823923922[192] = 0;
   out_8300016174823923922[193] = 0;
   out_8300016174823923922[194] = 0;
   out_8300016174823923922[195] = 0;
   out_8300016174823923922[196] = 0;
   out_8300016174823923922[197] = 0;
   out_8300016174823923922[198] = 0;
   out_8300016174823923922[199] = 0;
   out_8300016174823923922[200] = 0;
   out_8300016174823923922[201] = 0;
   out_8300016174823923922[202] = 0;
   out_8300016174823923922[203] = 0;
   out_8300016174823923922[204] = 0;
   out_8300016174823923922[205] = 0;
   out_8300016174823923922[206] = 0;
   out_8300016174823923922[207] = 0;
   out_8300016174823923922[208] = 0;
   out_8300016174823923922[209] = 1;
   out_8300016174823923922[210] = 0;
   out_8300016174823923922[211] = 0;
   out_8300016174823923922[212] = 0;
   out_8300016174823923922[213] = 0;
   out_8300016174823923922[214] = 0;
   out_8300016174823923922[215] = 0;
   out_8300016174823923922[216] = 0;
   out_8300016174823923922[217] = 0;
   out_8300016174823923922[218] = 0;
   out_8300016174823923922[219] = 0;
   out_8300016174823923922[220] = 0;
   out_8300016174823923922[221] = 0;
   out_8300016174823923922[222] = 0;
   out_8300016174823923922[223] = 0;
   out_8300016174823923922[224] = 0;
   out_8300016174823923922[225] = 0;
   out_8300016174823923922[226] = 0;
   out_8300016174823923922[227] = 0;
   out_8300016174823923922[228] = 1;
   out_8300016174823923922[229] = 0;
   out_8300016174823923922[230] = 0;
   out_8300016174823923922[231] = 0;
   out_8300016174823923922[232] = 0;
   out_8300016174823923922[233] = 0;
   out_8300016174823923922[234] = 0;
   out_8300016174823923922[235] = 0;
   out_8300016174823923922[236] = 0;
   out_8300016174823923922[237] = 0;
   out_8300016174823923922[238] = 0;
   out_8300016174823923922[239] = 0;
   out_8300016174823923922[240] = 0;
   out_8300016174823923922[241] = 0;
   out_8300016174823923922[242] = 0;
   out_8300016174823923922[243] = 0;
   out_8300016174823923922[244] = 0;
   out_8300016174823923922[245] = 0;
   out_8300016174823923922[246] = 0;
   out_8300016174823923922[247] = 1;
   out_8300016174823923922[248] = 0;
   out_8300016174823923922[249] = 0;
   out_8300016174823923922[250] = 0;
   out_8300016174823923922[251] = 0;
   out_8300016174823923922[252] = 0;
   out_8300016174823923922[253] = 0;
   out_8300016174823923922[254] = 0;
   out_8300016174823923922[255] = 0;
   out_8300016174823923922[256] = 0;
   out_8300016174823923922[257] = 0;
   out_8300016174823923922[258] = 0;
   out_8300016174823923922[259] = 0;
   out_8300016174823923922[260] = 0;
   out_8300016174823923922[261] = 0;
   out_8300016174823923922[262] = 0;
   out_8300016174823923922[263] = 0;
   out_8300016174823923922[264] = 0;
   out_8300016174823923922[265] = 0;
   out_8300016174823923922[266] = 1;
   out_8300016174823923922[267] = 0;
   out_8300016174823923922[268] = 0;
   out_8300016174823923922[269] = 0;
   out_8300016174823923922[270] = 0;
   out_8300016174823923922[271] = 0;
   out_8300016174823923922[272] = 0;
   out_8300016174823923922[273] = 0;
   out_8300016174823923922[274] = 0;
   out_8300016174823923922[275] = 0;
   out_8300016174823923922[276] = 0;
   out_8300016174823923922[277] = 0;
   out_8300016174823923922[278] = 0;
   out_8300016174823923922[279] = 0;
   out_8300016174823923922[280] = 0;
   out_8300016174823923922[281] = 0;
   out_8300016174823923922[282] = 0;
   out_8300016174823923922[283] = 0;
   out_8300016174823923922[284] = 0;
   out_8300016174823923922[285] = 1;
   out_8300016174823923922[286] = 0;
   out_8300016174823923922[287] = 0;
   out_8300016174823923922[288] = 0;
   out_8300016174823923922[289] = 0;
   out_8300016174823923922[290] = 0;
   out_8300016174823923922[291] = 0;
   out_8300016174823923922[292] = 0;
   out_8300016174823923922[293] = 0;
   out_8300016174823923922[294] = 0;
   out_8300016174823923922[295] = 0;
   out_8300016174823923922[296] = 0;
   out_8300016174823923922[297] = 0;
   out_8300016174823923922[298] = 0;
   out_8300016174823923922[299] = 0;
   out_8300016174823923922[300] = 0;
   out_8300016174823923922[301] = 0;
   out_8300016174823923922[302] = 0;
   out_8300016174823923922[303] = 0;
   out_8300016174823923922[304] = 1;
   out_8300016174823923922[305] = 0;
   out_8300016174823923922[306] = 0;
   out_8300016174823923922[307] = 0;
   out_8300016174823923922[308] = 0;
   out_8300016174823923922[309] = 0;
   out_8300016174823923922[310] = 0;
   out_8300016174823923922[311] = 0;
   out_8300016174823923922[312] = 0;
   out_8300016174823923922[313] = 0;
   out_8300016174823923922[314] = 0;
   out_8300016174823923922[315] = 0;
   out_8300016174823923922[316] = 0;
   out_8300016174823923922[317] = 0;
   out_8300016174823923922[318] = 0;
   out_8300016174823923922[319] = 0;
   out_8300016174823923922[320] = 0;
   out_8300016174823923922[321] = 0;
   out_8300016174823923922[322] = 0;
   out_8300016174823923922[323] = 1;
}
void h_4(double *state, double *unused, double *out_5675926827781166716) {
   out_5675926827781166716[0] = state[6] + state[9];
   out_5675926827781166716[1] = state[7] + state[10];
   out_5675926827781166716[2] = state[8] + state[11];
}
void H_4(double *state, double *unused, double *out_1409841041549557427) {
   out_1409841041549557427[0] = 0;
   out_1409841041549557427[1] = 0;
   out_1409841041549557427[2] = 0;
   out_1409841041549557427[3] = 0;
   out_1409841041549557427[4] = 0;
   out_1409841041549557427[5] = 0;
   out_1409841041549557427[6] = 1;
   out_1409841041549557427[7] = 0;
   out_1409841041549557427[8] = 0;
   out_1409841041549557427[9] = 1;
   out_1409841041549557427[10] = 0;
   out_1409841041549557427[11] = 0;
   out_1409841041549557427[12] = 0;
   out_1409841041549557427[13] = 0;
   out_1409841041549557427[14] = 0;
   out_1409841041549557427[15] = 0;
   out_1409841041549557427[16] = 0;
   out_1409841041549557427[17] = 0;
   out_1409841041549557427[18] = 0;
   out_1409841041549557427[19] = 0;
   out_1409841041549557427[20] = 0;
   out_1409841041549557427[21] = 0;
   out_1409841041549557427[22] = 0;
   out_1409841041549557427[23] = 0;
   out_1409841041549557427[24] = 0;
   out_1409841041549557427[25] = 1;
   out_1409841041549557427[26] = 0;
   out_1409841041549557427[27] = 0;
   out_1409841041549557427[28] = 1;
   out_1409841041549557427[29] = 0;
   out_1409841041549557427[30] = 0;
   out_1409841041549557427[31] = 0;
   out_1409841041549557427[32] = 0;
   out_1409841041549557427[33] = 0;
   out_1409841041549557427[34] = 0;
   out_1409841041549557427[35] = 0;
   out_1409841041549557427[36] = 0;
   out_1409841041549557427[37] = 0;
   out_1409841041549557427[38] = 0;
   out_1409841041549557427[39] = 0;
   out_1409841041549557427[40] = 0;
   out_1409841041549557427[41] = 0;
   out_1409841041549557427[42] = 0;
   out_1409841041549557427[43] = 0;
   out_1409841041549557427[44] = 1;
   out_1409841041549557427[45] = 0;
   out_1409841041549557427[46] = 0;
   out_1409841041549557427[47] = 1;
   out_1409841041549557427[48] = 0;
   out_1409841041549557427[49] = 0;
   out_1409841041549557427[50] = 0;
   out_1409841041549557427[51] = 0;
   out_1409841041549557427[52] = 0;
   out_1409841041549557427[53] = 0;
}
void h_10(double *state, double *unused, double *out_8750987864429512631) {
   out_8750987864429512631[0] = 9.8100000000000005*sin(state[1]) - state[4]*state[8] + state[5]*state[7] + state[12] + state[15];
   out_8750987864429512631[1] = -9.8100000000000005*sin(state[0])*cos(state[1]) + state[3]*state[8] - state[5]*state[6] + state[13] + state[16];
   out_8750987864429512631[2] = -9.8100000000000005*cos(state[0])*cos(state[1]) - state[3]*state[7] + state[4]*state[6] + state[14] + state[17];
}
void H_10(double *state, double *unused, double *out_6717007971641270917) {
   out_6717007971641270917[0] = 0;
   out_6717007971641270917[1] = 9.8100000000000005*cos(state[1]);
   out_6717007971641270917[2] = 0;
   out_6717007971641270917[3] = 0;
   out_6717007971641270917[4] = -state[8];
   out_6717007971641270917[5] = state[7];
   out_6717007971641270917[6] = 0;
   out_6717007971641270917[7] = state[5];
   out_6717007971641270917[8] = -state[4];
   out_6717007971641270917[9] = 0;
   out_6717007971641270917[10] = 0;
   out_6717007971641270917[11] = 0;
   out_6717007971641270917[12] = 1;
   out_6717007971641270917[13] = 0;
   out_6717007971641270917[14] = 0;
   out_6717007971641270917[15] = 1;
   out_6717007971641270917[16] = 0;
   out_6717007971641270917[17] = 0;
   out_6717007971641270917[18] = -9.8100000000000005*cos(state[0])*cos(state[1]);
   out_6717007971641270917[19] = 9.8100000000000005*sin(state[0])*sin(state[1]);
   out_6717007971641270917[20] = 0;
   out_6717007971641270917[21] = state[8];
   out_6717007971641270917[22] = 0;
   out_6717007971641270917[23] = -state[6];
   out_6717007971641270917[24] = -state[5];
   out_6717007971641270917[25] = 0;
   out_6717007971641270917[26] = state[3];
   out_6717007971641270917[27] = 0;
   out_6717007971641270917[28] = 0;
   out_6717007971641270917[29] = 0;
   out_6717007971641270917[30] = 0;
   out_6717007971641270917[31] = 1;
   out_6717007971641270917[32] = 0;
   out_6717007971641270917[33] = 0;
   out_6717007971641270917[34] = 1;
   out_6717007971641270917[35] = 0;
   out_6717007971641270917[36] = 9.8100000000000005*sin(state[0])*cos(state[1]);
   out_6717007971641270917[37] = 9.8100000000000005*sin(state[1])*cos(state[0]);
   out_6717007971641270917[38] = 0;
   out_6717007971641270917[39] = -state[7];
   out_6717007971641270917[40] = state[6];
   out_6717007971641270917[41] = 0;
   out_6717007971641270917[42] = state[4];
   out_6717007971641270917[43] = -state[3];
   out_6717007971641270917[44] = 0;
   out_6717007971641270917[45] = 0;
   out_6717007971641270917[46] = 0;
   out_6717007971641270917[47] = 0;
   out_6717007971641270917[48] = 0;
   out_6717007971641270917[49] = 0;
   out_6717007971641270917[50] = 1;
   out_6717007971641270917[51] = 0;
   out_6717007971641270917[52] = 0;
   out_6717007971641270917[53] = 1;
}
void h_13(double *state, double *unused, double *out_238562486394747173) {
   out_238562486394747173[0] = state[3];
   out_238562486394747173[1] = state[4];
   out_238562486394747173[2] = state[5];
}
void H_13(double *state, double *unused, double *out_9020472249866258356) {
   out_9020472249866258356[0] = 0;
   out_9020472249866258356[1] = 0;
   out_9020472249866258356[2] = 0;
   out_9020472249866258356[3] = 1;
   out_9020472249866258356[4] = 0;
   out_9020472249866258356[5] = 0;
   out_9020472249866258356[6] = 0;
   out_9020472249866258356[7] = 0;
   out_9020472249866258356[8] = 0;
   out_9020472249866258356[9] = 0;
   out_9020472249866258356[10] = 0;
   out_9020472249866258356[11] = 0;
   out_9020472249866258356[12] = 0;
   out_9020472249866258356[13] = 0;
   out_9020472249866258356[14] = 0;
   out_9020472249866258356[15] = 0;
   out_9020472249866258356[16] = 0;
   out_9020472249866258356[17] = 0;
   out_9020472249866258356[18] = 0;
   out_9020472249866258356[19] = 0;
   out_9020472249866258356[20] = 0;
   out_9020472249866258356[21] = 0;
   out_9020472249866258356[22] = 1;
   out_9020472249866258356[23] = 0;
   out_9020472249866258356[24] = 0;
   out_9020472249866258356[25] = 0;
   out_9020472249866258356[26] = 0;
   out_9020472249866258356[27] = 0;
   out_9020472249866258356[28] = 0;
   out_9020472249866258356[29] = 0;
   out_9020472249866258356[30] = 0;
   out_9020472249866258356[31] = 0;
   out_9020472249866258356[32] = 0;
   out_9020472249866258356[33] = 0;
   out_9020472249866258356[34] = 0;
   out_9020472249866258356[35] = 0;
   out_9020472249866258356[36] = 0;
   out_9020472249866258356[37] = 0;
   out_9020472249866258356[38] = 0;
   out_9020472249866258356[39] = 0;
   out_9020472249866258356[40] = 0;
   out_9020472249866258356[41] = 1;
   out_9020472249866258356[42] = 0;
   out_9020472249866258356[43] = 0;
   out_9020472249866258356[44] = 0;
   out_9020472249866258356[45] = 0;
   out_9020472249866258356[46] = 0;
   out_9020472249866258356[47] = 0;
   out_9020472249866258356[48] = 0;
   out_9020472249866258356[49] = 0;
   out_9020472249866258356[50] = 0;
   out_9020472249866258356[51] = 0;
   out_9020472249866258356[52] = 0;
   out_9020472249866258356[53] = 0;
}
void h_14(double *state, double *unused, double *out_8020118018952404785) {
   out_8020118018952404785[0] = state[6];
   out_8020118018952404785[1] = state[7];
   out_8020118018952404785[2] = state[8];
}
void H_14(double *state, double *unused, double *out_5373081897889041956) {
   out_5373081897889041956[0] = 0;
   out_5373081897889041956[1] = 0;
   out_5373081897889041956[2] = 0;
   out_5373081897889041956[3] = 0;
   out_5373081897889041956[4] = 0;
   out_5373081897889041956[5] = 0;
   out_5373081897889041956[6] = 1;
   out_5373081897889041956[7] = 0;
   out_5373081897889041956[8] = 0;
   out_5373081897889041956[9] = 0;
   out_5373081897889041956[10] = 0;
   out_5373081897889041956[11] = 0;
   out_5373081897889041956[12] = 0;
   out_5373081897889041956[13] = 0;
   out_5373081897889041956[14] = 0;
   out_5373081897889041956[15] = 0;
   out_5373081897889041956[16] = 0;
   out_5373081897889041956[17] = 0;
   out_5373081897889041956[18] = 0;
   out_5373081897889041956[19] = 0;
   out_5373081897889041956[20] = 0;
   out_5373081897889041956[21] = 0;
   out_5373081897889041956[22] = 0;
   out_5373081897889041956[23] = 0;
   out_5373081897889041956[24] = 0;
   out_5373081897889041956[25] = 1;
   out_5373081897889041956[26] = 0;
   out_5373081897889041956[27] = 0;
   out_5373081897889041956[28] = 0;
   out_5373081897889041956[29] = 0;
   out_5373081897889041956[30] = 0;
   out_5373081897889041956[31] = 0;
   out_5373081897889041956[32] = 0;
   out_5373081897889041956[33] = 0;
   out_5373081897889041956[34] = 0;
   out_5373081897889041956[35] = 0;
   out_5373081897889041956[36] = 0;
   out_5373081897889041956[37] = 0;
   out_5373081897889041956[38] = 0;
   out_5373081897889041956[39] = 0;
   out_5373081897889041956[40] = 0;
   out_5373081897889041956[41] = 0;
   out_5373081897889041956[42] = 0;
   out_5373081897889041956[43] = 0;
   out_5373081897889041956[44] = 1;
   out_5373081897889041956[45] = 0;
   out_5373081897889041956[46] = 0;
   out_5373081897889041956[47] = 0;
   out_5373081897889041956[48] = 0;
   out_5373081897889041956[49] = 0;
   out_5373081897889041956[50] = 0;
   out_5373081897889041956[51] = 0;
   out_5373081897889041956[52] = 0;
   out_5373081897889041956[53] = 0;
}
#include <eigen3/Eigen/Dense>
#include <iostream>

typedef Eigen::Matrix<double, DIM, DIM, Eigen::RowMajor> DDM;
typedef Eigen::Matrix<double, EDIM, EDIM, Eigen::RowMajor> EEM;
typedef Eigen::Matrix<double, DIM, EDIM, Eigen::RowMajor> DEM;

void predict(double *in_x, double *in_P, double *in_Q, double dt) {
  typedef Eigen::Matrix<double, MEDIM, MEDIM, Eigen::RowMajor> RRM;

  double nx[DIM] = {0};
  double in_F[EDIM*EDIM] = {0};

  // functions from sympy
  f_fun(in_x, dt, nx);
  F_fun(in_x, dt, in_F);


  EEM F(in_F);
  EEM P(in_P);
  EEM Q(in_Q);

  RRM F_main = F.topLeftCorner(MEDIM, MEDIM);
  P.topLeftCorner(MEDIM, MEDIM) = (F_main * P.topLeftCorner(MEDIM, MEDIM)) * F_main.transpose();
  P.topRightCorner(MEDIM, EDIM - MEDIM) = F_main * P.topRightCorner(MEDIM, EDIM - MEDIM);
  P.bottomLeftCorner(EDIM - MEDIM, MEDIM) = P.bottomLeftCorner(EDIM - MEDIM, MEDIM) * F_main.transpose();

  P = P + dt*Q;

  // copy out state
  memcpy(in_x, nx, DIM * sizeof(double));
  memcpy(in_P, P.data(), EDIM * EDIM * sizeof(double));
}

// note: extra_args dim only correct when null space projecting
// otherwise 1
template <int ZDIM, int EADIM, bool MAHA_TEST>
void update(double *in_x, double *in_P, Hfun h_fun, Hfun H_fun, Hfun Hea_fun, double *in_z, double *in_R, double *in_ea, double MAHA_THRESHOLD) {
  typedef Eigen::Matrix<double, ZDIM, ZDIM, Eigen::RowMajor> ZZM;
  typedef Eigen::Matrix<double, ZDIM, DIM, Eigen::RowMajor> ZDM;
  typedef Eigen::Matrix<double, Eigen::Dynamic, EDIM, Eigen::RowMajor> XEM;
  //typedef Eigen::Matrix<double, EDIM, ZDIM, Eigen::RowMajor> EZM;
  typedef Eigen::Matrix<double, Eigen::Dynamic, 1> X1M;
  typedef Eigen::Matrix<double, Eigen::Dynamic, Eigen::Dynamic, Eigen::RowMajor> XXM;

  double in_hx[ZDIM] = {0};
  double in_H[ZDIM * DIM] = {0};
  double in_H_mod[EDIM * DIM] = {0};
  double delta_x[EDIM] = {0};
  double x_new[DIM] = {0};


  // state x, P
  Eigen::Matrix<double, ZDIM, 1> z(in_z);
  EEM P(in_P);
  ZZM pre_R(in_R);

  // functions from sympy
  h_fun(in_x, in_ea, in_hx);
  H_fun(in_x, in_ea, in_H);
  ZDM pre_H(in_H);

  // get y (y = z - hx)
  Eigen::Matrix<double, ZDIM, 1> pre_y(in_hx); pre_y = z - pre_y;
  X1M y; XXM H; XXM R;
  if (Hea_fun){
    typedef Eigen::Matrix<double, ZDIM, EADIM, Eigen::RowMajor> ZAM;
    double in_Hea[ZDIM * EADIM] = {0};
    Hea_fun(in_x, in_ea, in_Hea);
    ZAM Hea(in_Hea);
    XXM A = Hea.transpose().fullPivLu().kernel();


    y = A.transpose() * pre_y;
    H = A.transpose() * pre_H;
    R = A.transpose() * pre_R * A;
  } else {
    y = pre_y;
    H = pre_H;
    R = pre_R;
  }
  // get modified H
  H_mod_fun(in_x, in_H_mod);
  DEM H_mod(in_H_mod);
  XEM H_err = H * H_mod;

  // Do mahalobis distance test
  if (MAHA_TEST){
    XXM a = (H_err * P * H_err.transpose() + R).inverse();
    double maha_dist = y.transpose() * a * y;
    if (maha_dist > MAHA_THRESHOLD){
      R = 1.0e16 * R;
    }
  }

  // Outlier resilient weighting
  double weight = 1;//(1.5)/(1 + y.squaredNorm()/R.sum());

  // kalman gains and I_KH
  XXM S = ((H_err * P) * H_err.transpose()) + R/weight;
  XEM KT = S.fullPivLu().solve(H_err * P.transpose());
  //EZM K = KT.transpose(); TODO: WHY DOES THIS NOT COMPILE?
  //EZM K = S.fullPivLu().solve(H_err * P.transpose()).transpose();
  //std::cout << "Here is the matrix rot:\n" << K << std::endl;
  EEM I_KH = Eigen::Matrix<double, EDIM, EDIM>::Identity() - (KT.transpose() * H_err);

  // update state by injecting dx
  Eigen::Matrix<double, EDIM, 1> dx(delta_x);
  dx  = (KT.transpose() * y);
  memcpy(delta_x, dx.data(), EDIM * sizeof(double));
  err_fun(in_x, delta_x, x_new);
  Eigen::Matrix<double, DIM, 1> x(x_new);

  // update cov
  P = ((I_KH * P) * I_KH.transpose()) + ((KT.transpose() * R) * KT);

  // copy out state
  memcpy(in_x, x.data(), DIM * sizeof(double));
  memcpy(in_P, P.data(), EDIM * EDIM * sizeof(double));
  memcpy(in_z, y.data(), y.rows() * sizeof(double));
}




}
extern "C" {

void pose_update_4(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea) {
  update<3, 3, 0>(in_x, in_P, h_4, H_4, NULL, in_z, in_R, in_ea, MAHA_THRESH_4);
}
void pose_update_10(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea) {
  update<3, 3, 0>(in_x, in_P, h_10, H_10, NULL, in_z, in_R, in_ea, MAHA_THRESH_10);
}
void pose_update_13(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea) {
  update<3, 3, 0>(in_x, in_P, h_13, H_13, NULL, in_z, in_R, in_ea, MAHA_THRESH_13);
}
void pose_update_14(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea) {
  update<3, 3, 0>(in_x, in_P, h_14, H_14, NULL, in_z, in_R, in_ea, MAHA_THRESH_14);
}
void pose_err_fun(double *nom_x, double *delta_x, double *out_2753667128402495259) {
  err_fun(nom_x, delta_x, out_2753667128402495259);
}
void pose_inv_err_fun(double *nom_x, double *true_x, double *out_2625188165668825557) {
  inv_err_fun(nom_x, true_x, out_2625188165668825557);
}
void pose_H_mod_fun(double *state, double *out_6790463842423667340) {
  H_mod_fun(state, out_6790463842423667340);
}
void pose_f_fun(double *state, double dt, double *out_3776048085992384559) {
  f_fun(state,  dt, out_3776048085992384559);
}
void pose_F_fun(double *state, double dt, double *out_8300016174823923922) {
  F_fun(state,  dt, out_8300016174823923922);
}
void pose_h_4(double *state, double *unused, double *out_5675926827781166716) {
  h_4(state, unused, out_5675926827781166716);
}
void pose_H_4(double *state, double *unused, double *out_1409841041549557427) {
  H_4(state, unused, out_1409841041549557427);
}
void pose_h_10(double *state, double *unused, double *out_8750987864429512631) {
  h_10(state, unused, out_8750987864429512631);
}
void pose_H_10(double *state, double *unused, double *out_6717007971641270917) {
  H_10(state, unused, out_6717007971641270917);
}
void pose_h_13(double *state, double *unused, double *out_238562486394747173) {
  h_13(state, unused, out_238562486394747173);
}
void pose_H_13(double *state, double *unused, double *out_9020472249866258356) {
  H_13(state, unused, out_9020472249866258356);
}
void pose_h_14(double *state, double *unused, double *out_8020118018952404785) {
  h_14(state, unused, out_8020118018952404785);
}
void pose_H_14(double *state, double *unused, double *out_5373081897889041956) {
  H_14(state, unused, out_5373081897889041956);
}
void pose_predict(double *in_x, double *in_P, double *in_Q, double dt) {
  predict(in_x, in_P, in_Q, dt);
}
}

const EKF pose = {
  .name = "pose",
  .kinds = { 4, 10, 13, 14 },
  .feature_kinds = {  },
  .f_fun = pose_f_fun,
  .F_fun = pose_F_fun,
  .err_fun = pose_err_fun,
  .inv_err_fun = pose_inv_err_fun,
  .H_mod_fun = pose_H_mod_fun,
  .predict = pose_predict,
  .hs = {
    { 4, pose_h_4 },
    { 10, pose_h_10 },
    { 13, pose_h_13 },
    { 14, pose_h_14 },
  },
  .Hs = {
    { 4, pose_H_4 },
    { 10, pose_H_10 },
    { 13, pose_H_13 },
    { 14, pose_H_14 },
  },
  .updates = {
    { 4, pose_update_4 },
    { 10, pose_update_10 },
    { 13, pose_update_13 },
    { 14, pose_update_14 },
  },
  .Hes = {
  },
  .sets = {
  },
  .extra_routines = {
  },
};

ekf_lib_init(pose)
